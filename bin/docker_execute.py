"""Host-side Docker wrapper for SkillProbe.

Spins up a container, runs the agent inside it, copies back results,
and then the container is auto-removed. All analysis (enrich, extract,
summarize, tree insert) happens locally after the container exits.

Usage:
    python bin/docker_execute.py \
        --prompt "fix the failing tests" \
        --setup-script ./setup.sh \
        --skill ./skills/my-skill \
        --output-dir ./runs/demo
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from enrich_session import enrich_session
from extract_run_steps import extract_steps
from run_bundle import RunBundle, write_json
from summarize_prefixes import summarize_steps

import subprocess
import uuid
from datetime import datetime, timezone


def default_artifact_root() -> Path:
    return Path(__file__).resolve().parents[1] / "artifacts"


def archive_run_directory(
    source_dir: str | Path,
    archive_root: str | Path | None = None,
    archive_group: str | None = None,
    archive_name: str | None = None,
) -> Path:
    source = Path(source_dir).resolve()
    root = Path(archive_root or default_artifact_root()).resolve()

    try:
        if source.is_relative_to(root):
            return source
    except AttributeError:
        source_str = str(source)
        root_str = str(root)
        if source_str == root_str or source_str.startswith(root_str + os.sep):
            return source

    group = archive_group or f"docker_execution_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    name = archive_name or f"docker_session_{source.name}"
    destination = root / group / name
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination)
    return destination


def archived_bundle_dict(bundle: RunBundle, source_dir: str | Path, archive_dir: str | Path) -> dict:
    source = Path(source_dir).resolve()
    archive = Path(archive_dir).resolve()

    def relocate(value: str | None) -> str | None:
        if not value:
            return value
        path = Path(value)
        try:
            resolved = path.resolve()
        except FileNotFoundError:
            resolved = path if path.is_absolute() else (source / path).resolve()
        try:
            relative = resolved.relative_to(source)
            return str(archive / relative)
        except ValueError:
            return str(path)

    data = bundle.to_dict()
    data["run_dir"] = str(archive)
    data["session_file"] = relocate(bundle.session_file)
    data["diff_dir"] = relocate(bundle.diff_dir)
    data["artifacts"] = {
        key: relocate(value) for key, value in bundle.artifacts.items()
    }
    metadata = dict(bundle.metadata)
    metadata["artifact_archive_dir"] = str(archive)
    data["metadata"] = metadata
    return data


def docker_execute(
    prompt: str,
    setup_script: str,
    output_dir: str,
    skill_path: str | None = None,
    image: str = "summary-probe:latest",
    model: str = "closeai/glm-5",
    pi_bin: str | None = None,
    archive_root: str | None = None,
    archive_group: str | None = None,
    archive_name: str | None = None,
    no_llm: bool = False,
) -> str:
    """Run the agent in Docker and return the path to run.json."""
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    os.chmod(output, 0o777)
    container_name = f"skillprobe-{int(time.time())}-{os.getpid()}"

    # --- Build docker run command ---
    docker_cmd = [
        "docker", "run",
        "--rm",
        "--name", container_name,
        "--network=host",
        # Pass API key for the extension / any LLM calls inside container
        "-e", f"CLOSE_API_KEY={os.environ.get('CLOSE_API_KEY', '')}",
        # Mount setup script
        "-v", f"{Path(setup_script).resolve()}:/input/setup.sh:ro",
        # Mount output directory
        "-v", f"{output}:/output",
    ]

    # Mount skill if provided
    if skill_path:
        skill_resolved = Path(skill_path).resolve()
        docker_cmd.extend(["-v", f"{skill_resolved}:/input/skill:ro"])

    # Container entrypoint
    docker_cmd.extend([
        "--entrypoint", "/usr/bin/python3",
        image,
        "/home/agent/.summary-probe/bin/container_entry.py",
        "--setup-script", "/input/setup.sh",
        "--prompt", prompt,
        "--output-dir", "/output",
        "--model", model,
    ])
    if pi_bin:
        docker_cmd.extend(["--pi-bin", pi_bin])
    if skill_path:
        docker_cmd.extend(["--skill", "/input/skill"])

    # --- Run the container ---
    print(f"[docker_execute] starting container: {container_name}")
    print(f"[docker_execute] image: {image}")
    print(f"[docker_execute] output: {output}")

    result = subprocess.run(docker_cmd, text=True)

    if result.returncode != 0:
        print(f"[docker_execute] container exited with code {result.returncode}")
        # Don't fail hard — we may still have partial output to analyze

    # --- Post-process locally ---
    raw_session = output / "raw.jsonl"
    if not raw_session.exists():
        print("[docker_execute] ERROR: no raw.jsonl found in output — pi may not have run")
        sys.exit(1)

    print("[docker_execute] container finished, running local analysis...")

    # Enrich session with diffs
    diff_dir = str(output / "diffs")
    enriched_path = enrich_session(
        str(raw_session), diff_dir, str(output / "raw.enriched.jsonl")
    )

    # Extract canonical steps
    steps_path = extract_steps(enriched_path, str(output / "raw.enriched.steps.json"))

    # Summarize prefixes
    summaries_path = summarize_steps(
        steps_path, str(output / "summaries.json"), use_llm=not no_llm
    )

    # Build run bundle
    run_id = f"run_{uuid.uuid4().hex[:12]}"
    bundle = RunBundle(
        run_id=run_id,
        run_dir=str(output),
        prompt=prompt,
        mode="docker",
        model=model,
        skill_path=str(Path(skill_path).resolve()) if skill_path else None,
        skill_cmd=None,
        session_file=str(raw_session),
        diff_dir=diff_dir,
        artifacts={
            "raw_session": str(raw_session),
            "enriched_session": str(Path(enriched_path).resolve()),
            "steps": str(Path(steps_path).resolve()),
            "summaries": str(Path(summaries_path).resolve()),
            "stdout": str(output / "pi.stdout.txt"),
        },
        metadata={
            "created_at": datetime.now(timezone.utc).isoformat(),
            "image": image,
            "container_name": container_name,
            "docker_exit_code": result.returncode,
        },
    )
    bundle_path = output / "run.json"
    bundle.save(bundle_path)

    archive_path = archive_run_directory(
        source_dir=output,
        archive_root=archive_root,
        archive_group=archive_group,
        archive_name=archive_name or f"docker_session_{run_id}",
    )
    bundle.metadata["artifact_archive_dir"] = str(archive_path)
    bundle.save(bundle_path)
    write_json(archive_path / "run.json", archived_bundle_dict(bundle, output, archive_path))

    print(f"[docker_execute] run bundle written: {bundle_path}")
    print(f"[docker_execute] archived copy: {archive_path}")
    print(f"[docker_execute] run_id: {run_id}")
    return str(bundle_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Execute one SkillProbe test case in Docker.")
    parser.add_argument("--prompt", required=True, help="Prompt to give to the agent")
    parser.add_argument("--setup-script", required=True, help="Path to setup.sh on the host")
    parser.add_argument("--output-dir", required=True, help="Host directory for all outputs")
    parser.add_argument("--skill", help="Path to skill directory on the host")
    parser.add_argument("--image", default="summary-probe:latest")
    parser.add_argument("--model", default="closeai/glm-5")
    parser.add_argument("--pi-bin", help="Override pi binary path inside the container")
    parser.add_argument("--artifact-root", help="Repo-local directory for archived execution copies")
    parser.add_argument("--artifact-group", help="Top-level archive group name for this execution")
    parser.add_argument("--artifact-name", help="Leaf archive folder name for this Docker session")
    parser.add_argument("--no-llm", action="store_true", help="Use heuristic fallbacks for summarization")
    args = parser.parse_args()

    docker_execute(
        prompt=args.prompt,
        setup_script=args.setup_script,
        output_dir=args.output_dir,
        skill_path=args.skill,
        image=args.image,
        model=args.model,
        pi_bin=args.pi_bin,
        archive_root=args.artifact_root,
        archive_group=args.artifact_group,
        archive_name=args.artifact_name,
        no_llm=args.no_llm,
    )


if __name__ == "__main__":
    main()
