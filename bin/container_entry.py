"""Container-side entrypoint for one SkillProbe execution.

Runs inside the Docker container. Responsibilities:
  1. Create a temporary working directory
  2. Run the setup script to prepare the environment
  3. Run pi with the skill and prompt
  4. Copy back session data, diffs, workspace, and stdout to /output
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


PROBE_HOME = Path(os.environ.get("SUMMARY_PROBE_HOME", "/home/agent/.summary-probe"))
PI_DIR = Path(os.environ.get("PI_CODING_AGENT_DIR", str(Path.home() / ".pi" / "agent")))
SESSION_ROOT = PI_DIR / "sessions"
EXTENSION_PATH = PROBE_HOME / "extensions" / "env-snapshot.ts"


def list_session_files() -> list[str]:
    if not SESSION_ROOT.exists():
        return []
    return sorted(str(p) for p in SESSION_ROOT.rglob("*.jsonl"))


def find_new_session(before: list[str], after: list[str]) -> str | None:
    before_set = set(before)
    new = [p for p in after if p not in before_set]
    if new:
        return new[-1]
    # Fallback: most recently modified
    all_files = list_session_files()
    if all_files:
        return max(all_files, key=lambda p: Path(p).stat().st_mtime)
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Container entrypoint for SkillProbe.")
    parser.add_argument("--setup-script", required=True, help="Path to setup.sh inside the container")
    parser.add_argument("--prompt", required=True, help="Prompt to give to the agent")
    parser.add_argument("--output-dir", required=True, help="Where to write all outputs (mounted from host)")
    parser.add_argument("--skill", help="Path to skill directory inside the container")
    parser.add_argument("--model", default="closeai/glm-5", help="Model identifier for pi")
    parser.add_argument("--pi-bin", default=os.environ.get("PI_BIN", "pi"))
    args = parser.parse_args()

    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)

    # --- Step 1: Create a temporary working directory ---
    workdir = tempfile.mkdtemp(prefix="skillprobe-work-")
    print(f"[container] working directory: {workdir}")

    # --- Step 2: Run setup script ---
    print(f"[container] running setup script: {args.setup_script}")
    setup_log = output / "setup.stdout.txt"
    with open(setup_log, "w", encoding="utf-8") as log:
        setup_result = subprocess.run(
            ["bash", args.setup_script],
            cwd=workdir,
            text=True,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    (output / "setup.exit_code").write_text(str(setup_result.returncode))
    if setup_result.returncode != 0:
        print(f"[container] setup script failed with exit code {setup_result.returncode}")
        sys.exit(1)
    print("[container] setup script completed")

    # --- Step 3: Run pi ---
    diff_dir = output / "diffs"
    diff_dir.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["SUMMARY_PROBE_TRACE_DIR"] = str(diff_dir)

    sessions_before = list_session_files()

    pi_cmd = [
        args.pi_bin,
        "-e", str(EXTENSION_PATH),
        "--model", args.model,
        "-p",
    ]
    if args.skill:
        pi_cmd.extend(["--skill", str(Path(args.skill).resolve())])
    pi_cmd.append(args.prompt)

    print(f"[container] running pi: {' '.join(pi_cmd[:6])}...")
    stdout_path = output / "pi.stdout.txt"
    with open(stdout_path, "w", encoding="utf-8") as stdout_handle:
        pi_result = subprocess.run(
            pi_cmd,
            cwd=workdir,
            env=env,
            text=True,
            stdout=stdout_handle,
            stderr=subprocess.STDOUT,
        )
    (output / "pi.exit_code").write_text(str(pi_result.returncode))
    print(f"[container] pi finished with exit code {pi_result.returncode}")

    # --- Step 4: Copy back artifacts ---

    # 4a: Session JSONL
    sessions_after = list_session_files()
    session_file = find_new_session(sessions_before, sessions_after)
    if session_file:
        dest = output / "raw.jsonl"
        shutil.copy2(session_file, dest)
        print(f"[container] copied session: {session_file} -> {dest}")
    else:
        print("[container] WARNING: no session file found")

    # 4b: Copy entire sessions dir for safety
    sessions_out = output / "sessions"
    if SESSION_ROOT.exists():
        shutil.copytree(str(SESSION_ROOT), str(sessions_out), dirs_exist_ok=True)
        print(f"[container] copied sessions dir -> {sessions_out}")

    # 4c: Workspace snapshot
    workspace_out = output / "workspace"
    if Path(workdir).exists():
        for child in Path(workdir).iterdir():
            if child.name == ".git":
                continue
            dest = workspace_out / child.name
            if child.is_dir():
                shutil.copytree(child, dest, dirs_exist_ok=True)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(child, dest)
        print(f"[container] copied workspace -> {workspace_out}")

    # 4d: Diffs are already in output/diffs (written directly by the extension)

    # 4e: Write a container metadata file
    meta = {
        "workdir": workdir,
        "setup_exit_code": setup_result.returncode,
        "pi_exit_code": pi_result.returncode,
        "session_file": session_file,
        "model": args.model,
        "skill": args.skill,
        "prompt": args.prompt,
    }
    with open(output / "container_meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)

    print("[container] done")
    if pi_result.returncode != 0:
        sys.exit(pi_result.returncode)


if __name__ == "__main__":
    main()
