from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_client import chat_completion_json
from prompts import prefix_summary_prompt


def load_steps(path: str) -> List[Dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _heuristic_summary(prefix_steps: List[Dict[str, Any]]) -> Dict[str, Any]:
    last = prefix_steps[-1]
    action = last.get("action") or {}
    observation = last.get("observation") or {}
    effects = last.get("effects") or {}
    tool_name = action.get("name") or observation.get("toolName") or "unknown"
    conclusion = "tool interaction completed"
    if observation.get("isError"):
        conclusion = "previous action encountered an error"
    elif effects.get("counts", {}).get("modified", 0) > 0 or effects.get("counts", {}).get("added", 0) > 0:
        conclusion = "previous action changed the environment"
    raw_summary = (
        f"At this point, the agent is trying to make progress through {tool_name}. "
        f"Based on the latest observation, it concludes that {conclusion}. "
        f"Therefore it decides to continue investigating or act on that result."
    )
    return {
        "objective": f"make progress using {tool_name}",
        "conclusion": conclusion,
        "evidence": [observation.get("rawText") or "no textual observation"],
        "next_action": last.get("finalText") or f"continue after {tool_name}",
        "prompt_environment_dependencies": [],
        "raw_summary": raw_summary,
    }


def summarize_prefix(prefix_steps: List[Dict[str, Any]], use_llm: bool = True) -> Dict[str, Any]:
    if use_llm:
        try:
            return chat_completion_json(prefix_summary_prompt(prefix_steps))
        except Exception as exc:
            print(f"[summarize_prefixes] LLM summary failed, falling back to heuristic: {exc}")
    return _heuristic_summary(prefix_steps)


def build_summary_records(steps: List[Dict[str, Any]], use_llm: bool = True) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    for depth in range(1, len(steps) + 1):
        prefix = steps[:depth]
        summary = summarize_prefix(prefix, use_llm=use_llm)
        last = prefix[-1]
        records.append(
            {
                "depth": depth,
                "stepId": last.get("stepId"),
                "summary": summary,
                "local_context": {
                    "action": last.get("action"),
                    "observation": last.get("observation"),
                    "effects": last.get("effects"),
                    "thoughtBefore": last.get("thoughtBefore"),
                    "thoughtAfter": last.get("thoughtAfter"),
                    "userText": last.get("userText"),
                },
            }
        )
    return records


def summarize_steps(steps_path: str, out_file: Optional[str] = None, use_llm: bool = True) -> str:
    steps = load_steps(steps_path)
    records = build_summary_records(steps, use_llm=use_llm)
    output = out_file or str(Path(steps_path).with_name("summaries.json"))
    with open(output, "w", encoding="utf-8") as handle:
        json.dump(records, handle, ensure_ascii=False, indent=2)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="Produce controlled prefix summaries from local steps.")
    parser.add_argument("steps_file")
    parser.add_argument("--out")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()
    print(summarize_steps(args.steps_file, args.out, use_llm=not args.no_llm))


if __name__ == "__main__":
    main()
