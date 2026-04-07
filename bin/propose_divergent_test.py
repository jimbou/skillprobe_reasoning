from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_client import chat_completion_json
from prompts import alternative_summary_prompt, divergent_test_prompt


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def heuristic_alternative(summary_record: Dict[str, Any]) -> Dict[str, Any]:
    summary = dict(summary_record["summary"])
    summary["conclusion"] = f"alternative to: {summary.get('conclusion', 'current conclusion')}"
    summary["next_action"] = f"alternative action to: {summary.get('next_action', 'current next action')}"
    summary["raw_summary"] = (
        "At this point, the agent should preserve the earlier prefix but reason differently here. "
        + summary.get("raw_summary", "")
    )
    return summary


def propose_divergent_test(
    summaries_file: str,
    target_depth: int,
    out_file: Optional[str] = None,
    use_llm: bool = True,
) -> str:
    records: List[Dict[str, Any]] = load_json(summaries_file)
    if target_depth < 1 or target_depth > len(records):
        raise ValueError(f"target depth must be between 1 and {len(records)}")

    preserved_prefix = records[: target_depth - 1]
    target_record = records[target_depth - 1]

    alternative = heuristic_alternative(target_record)
    if use_llm:
        try:
            alternative = chat_completion_json(
                alternative_summary_prompt(preserved_prefix, target_record["summary"])
            )
        except Exception as exc:
            print(f"[propose_divergent_test] LLM alternative summary failed: {exc}")

    proposal = {
        "preserved_prefix_depth": target_depth - 1,
        "target_depth": target_depth,
        "original_summary": target_record["summary"],
        "target_summary": alternative,
        "proposal": {
            "prompt": "",
            "env_description": "",
            "reasoning": "",
            "confidence": 0.0,
        },
    }

    if use_llm:
        try:
            proposal["proposal"] = chat_completion_json(
                divergent_test_prompt(preserved_prefix, alternative, target_record["local_context"])
            )
        except Exception as exc:
            print(f"[propose_divergent_test] LLM test generation failed: {exc}")
            proposal["proposal"] = {
                "prompt": "mutate the prompt to preserve the earlier reasoning but flip the target decision",
                "env_description": "mutate the environment so the earlier summaries still hold but the target decision changes",
                "reasoning": "heuristic fallback only",
                "confidence": 0.0,
            }

    output = out_file or str(Path(summaries_file).with_name("divergent_test_proposal.json"))
    with open(output, "w", encoding="utf-8") as handle:
        json.dump(proposal, handle, ensure_ascii=False, indent=2)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="Propose a divergence-oriented test case from prefix summaries.")
    parser.add_argument("--summaries", required=True)
    parser.add_argument("--target-depth", type=int, required=True)
    parser.add_argument("--out")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()
    print(propose_divergent_test(args.summaries, args.target_depth, args.out, use_llm=not args.no_llm))


if __name__ == "__main__":
    main()
