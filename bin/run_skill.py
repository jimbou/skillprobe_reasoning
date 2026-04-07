from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from enrich_session import enrich_session
from extract_run_steps import extract_steps
from run_bundle import RunBundle
from summarize_prefixes import summarize_steps


def list_session_files(session_root: str) -> List[str]:
    root = Path(session_root)
    if not root.exists():
        return []
    return sorted(str(path) for path in root.rglob("*.jsonl"))


def detect_session_file(before: List[str], after: List[str], session_root: str) -> str:
    before_set = set(before)
    candidates = [path for path in after if path not in before_set]
    if candidates:
        return candidates[-1]

    session_files = list_session_files(session_root)
    if not session_files:
        raise RuntimeError("Could not determine session file: no session JSONL files found")
    return max(session_files, key=lambda path: Path(path).stat().st_mtime)


def run_skill(
    prompt: str,
    output_dir: str,
    model: str,
    skill_path: Optional[str] = None,
    skill_cmd: Optional[str] = None,
    pi_bin: str = "pi",
    ext_path: Optional[str] = None,
    session_root: Optional[str] = None,
    diff_dir: Optional[str] = None,
    explicit_session_file: Optional[str] = None,
    no_llm: bool = False,
) -> RunBundle:
    run_dir = Path(output_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)

    home = Path(os.environ.get("SUMMARY_PROBE_HOME", Path(__file__).resolve().parents[1]))
    ext = Path(ext_path or home / "extensions" / "env-snapshot.ts").resolve()
    session_root_path = Path(session_root or Path.home() / ".pi" / "agent" / "sessions").resolve()
    diff_root = Path(diff_dir or run_dir / "diffs").resolve()
    diff_root.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["SUMMARY_PROBE_TRACE_DIR"] = str(diff_root)

    initial_prompt = prompt
    if skill_cmd:
        initial_prompt = f"/skill:{skill_cmd}" if not prompt else f"/skill:{skill_cmd}\n{prompt}"

    before = list_session_files(str(session_root_path))
    command = [pi_bin, "-e", str(ext), "--model", model, "-p"]
    if skill_path:
        command.extend(["--skill", str(Path(skill_path).resolve())])
    command.append(initial_prompt)

    stdout_path = run_dir / "pi.stdout.txt"
    with open(stdout_path, "w", encoding="utf-8") as stdout_handle:
        result = subprocess.run(
            command,
            cwd=os.getcwd(),
            env=env,
            text=True,
            stdout=stdout_handle,
            stderr=subprocess.STDOUT,
        )

    if result.returncode != 0:
        raise RuntimeError(f"pi run failed with exit code {result.returncode}")

    session_file = explicit_session_file or detect_session_file(before, list_session_files(str(session_root_path)), str(session_root_path))
    raw_session = run_dir / "raw.jsonl"
    shutil.copy2(session_file, raw_session)

    enriched_path = enrich_session(str(raw_session), str(diff_root), str(run_dir / "raw.enriched.jsonl"))
    steps_path = extract_steps(enriched_path, str(run_dir / "raw.enriched.steps.json"))
    summaries_path = summarize_steps(steps_path, str(run_dir / "summaries.json"), use_llm=not no_llm)

    run_id = f"run_{uuid.uuid4().hex[:12]}"
    bundle = RunBundle(
        run_id=run_id,
        run_dir=str(run_dir),
        prompt=prompt,
        mode="print",
        model=model,
        skill_path=str(Path(skill_path).resolve()) if skill_path else None,
        skill_cmd=skill_cmd,
        session_file=str(Path(session_file).resolve()),
        diff_dir=str(diff_root),
        artifacts={
            "raw_session": str(raw_session),
            "enriched_session": str(Path(enriched_path).resolve()),
            "steps": str(Path(steps_path).resolve()),
            "summaries": str(Path(summaries_path).resolve()),
            "stdout": str(stdout_path),
        },
        metadata={
            "created_at": datetime.now(timezone.utc).isoformat(),
            "cwd": os.getcwd(),
            "pi_bin": pi_bin,
        },
    )
    bundle.save(run_dir / "run.json")
    return bundle


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one observed skill execution and build a run bundle.")
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--model", default="closeai/glm-5")
    parser.add_argument("--skill")
    parser.add_argument("--skill-cmd")
    parser.add_argument("--pi-bin", default=os.environ.get("PI_BIN", "pi"))
    parser.add_argument("--ext-path")
    parser.add_argument("--session-root")
    parser.add_argument("--diff-dir")
    parser.add_argument("--session-file")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()

    bundle = run_skill(
        prompt=args.prompt,
        output_dir=args.output_dir,
        model=args.model,
        skill_path=args.skill,
        skill_cmd=args.skill_cmd,
        pi_bin=args.pi_bin,
        ext_path=args.ext_path,
        session_root=args.session_root,
        diff_dir=args.diff_dir,
        explicit_session_file=args.session_file,
        no_llm=args.no_llm,
    )
    print(Path(bundle.run_dir) / "run.json")


if __name__ == "__main__":
    main()
