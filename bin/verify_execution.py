from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_client import chat_completion_json
from prompts import verification_judgment_prompt
from run_bundle import RunBundle, read_json, write_json


def run_checks(checks: List[Dict[str, Any]], working_dir: str) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    for check in checks:
        command = check.get("command")
        if not command:
            continue
        try:
            proc = subprocess.run(
                ["bash", "-lc", command],
                cwd=working_dir,
                capture_output=True,
                text=True,
                timeout=120,
            )
            results.append(
                {
                    "description": check.get("description", command),
                    "command": command,
                    "passed": proc.returncode == 0,
                    "exit_code": proc.returncode,
                    "output": (proc.stdout + proc.stderr)[:4000],
                }
            )
        except Exception as exc:
            results.append(
                {
                    "description": check.get("description", command),
                    "command": command,
                    "passed": False,
                    "exit_code": -1,
                    "output": str(exc),
                }
            )
    return results


def heuristic_verdict(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not results:
        return {
            "verdict": "inconclusive",
            "confidence": 0.3,
            "summary": "No final checks were provided.",
            "issues": [],
        }
    passed = [result for result in results if result["passed"]]
    if len(passed) == len(results):
        return {
            "verdict": "pass",
            "confidence": 0.8,
            "summary": "All final checks passed.",
            "issues": [],
        }
    return {
        "verdict": "fail",
        "confidence": 0.8,
        "summary": "One or more final checks failed.",
        "issues": [result["description"] for result in results if not result["passed"]],
    }


def verify_run(
    run_bundle_path: str,
    checks_file: Optional[str] = None,
    workspace_dir: Optional[str] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    bundle = RunBundle.load(run_bundle_path)
    run_dir = Path(bundle.run_dir)
    workspace = Path(workspace_dir or run_dir / "workspace")
    checks = read_json(checks_file) if checks_file else []
    check_results = run_checks(checks, str(workspace)) if workspace.exists() else []

    final_text = ""
    stdout_path = Path(bundle.artifacts.get("stdout", ""))
    if stdout_path.exists():
        final_text = stdout_path.read_text(encoding="utf-8")[-4000:]

    verdict = heuristic_verdict(check_results)
    if use_llm:
        try:
            verdict = chat_completion_json(
                verification_judgment_prompt(bundle.prompt, check_results, final_text)
            )
        except Exception as exc:
            print(f"[verify_execution] LLM judgment failed, keeping heuristic verdict: {exc}")

    result = {
        "run_id": bundle.run_id,
        "verdict": verdict.get("verdict", "inconclusive"),
        "confidence": verdict.get("confidence", 0.0),
        "summary": verdict.get("summary", ""),
        "issues": verdict.get("issues", []),
        "check_results": check_results,
    }
    write_json(run_dir / "verification.json", result)
    bundle.metadata["verification"] = {
        "verdict": result["verdict"],
        "confidence": result["confidence"],
    }
    bundle.save(run_dir / "run.json")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Run final checks against a SummaryProbe run bundle.")
    parser.add_argument("--run-bundle", required=True)
    parser.add_argument("--checks-file")
    parser.add_argument("--workspace-dir")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()
    result = verify_run(
        args.run_bundle,
        checks_file=args.checks_file,
        workspace_dir=args.workspace_dir,
        use_llm=not args.no_llm,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
