from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_client import chat_completion_json
from prompts import prefix_preservation_prompt, target_divergence_prompt


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _heuristic_summary_similarity(a: Dict[str, Any], b: Dict[str, Any]) -> float:
    """Return 0.0–1.0 similarity score between two summary dicts."""
    keys = ("objective", "conclusion", "next_action")
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    matches = sum(1 for k in keys if a.get(k) == b.get(k))
    return matches / len(keys)


def _heuristic_prefix_preserved(
    expected: List[Dict[str, Any]],
    actual: List[Dict[str, Any]],
    threshold: float = 0.6,
) -> Dict[str, Any]:
    """Check prefix preservation using structural similarity."""
    for i, (exp, act) in enumerate(zip(expected, actual)):
        score = _heuristic_summary_similarity(exp.get("summary", {}), act.get("summary", {}))
        if score < threshold:
            return {
                "preserved": False,
                "first_mismatch_depth": i + 1,
                "explanation": f"heuristic similarity {score:.2f} < {threshold} at depth {i + 1}",
            }
    return {"preserved": True, "first_mismatch_depth": None, "explanation": "heuristic prefix match"}


def validate_branch(
    original_summaries_path: str,
    new_summaries_path: str,
    target_depth: int,
    target_summary_path: str | None = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    original: List[Dict[str, Any]] = load_json(original_summaries_path)
    new: List[Dict[str, Any]] = load_json(new_summaries_path)
    expected_prefix = original[: target_depth - 1]
    actual_prefix = new[: min(target_depth - 1, len(new))]

    prefix_result: Dict[str, Any]
    if len(actual_prefix) != len(expected_prefix):
        prefix_result = {
            "preserved": False,
            "first_mismatch_depth": len(actual_prefix) + 1,
            "explanation": "new run ended before the required prefix depth",
        }
    elif use_llm:
        try:
            prefix_result = chat_completion_json(prefix_preservation_prompt(expected_prefix, actual_prefix))
        except Exception as exc:
            print(f"[validate_branch] LLM prefix check failed, using heuristic: {exc}")
            prefix_result = _heuristic_prefix_preserved(expected_prefix, actual_prefix)
    else:
        prefix_result = _heuristic_prefix_preserved(expected_prefix, actual_prefix)

    target_summary = load_json(target_summary_path) if target_summary_path else None
    original_target = original[target_depth - 1]["summary"]
    actual_target = new[target_depth - 1]["summary"] if len(new) >= target_depth else {}

    if use_llm and len(new) >= target_depth:
        try:
            divergence_result = chat_completion_json(
                target_divergence_prompt(original_target, target_summary or {}, actual_target)
            )
        except Exception as exc:
            print(f"[validate_branch] LLM divergence check failed, using heuristic: {exc}")
            sim = _heuristic_summary_similarity(original_target, actual_target)
            target_sim = _heuristic_summary_similarity(actual_target, target_summary) if target_summary else 0.0
            divergence_result = {
                "diverged": sim < 0.6,
                "matched_target": target_sim >= 0.6,
                "explanation": f"heuristic: similarity to original={sim:.2f}, to target={target_sim:.2f}",
            }
    else:
        sim = _heuristic_summary_similarity(original_target, actual_target)
        target_sim = _heuristic_summary_similarity(actual_target, target_summary) if target_summary else 0.0
        divergence_result = {
            "diverged": sim < 0.6,
            "matched_target": target_sim >= 0.6,
            "explanation": f"heuristic: similarity to original={sim:.2f}, to target={target_sim:.2f}",
        }

    return {
        "prefix_preservation": prefix_result,
        "target_divergence": divergence_result,
        "valid_branch_test": bool(prefix_result.get("preserved")) and bool(divergence_result.get("diverged")),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate prefix preservation and target divergence for a new run.")
    parser.add_argument("--original-summaries", required=True)
    parser.add_argument("--new-summaries", required=True)
    parser.add_argument("--target-depth", type=int, required=True)
    parser.add_argument("--target-summary")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()
    result = validate_branch(
        args.original_summaries,
        args.new_summaries,
        args.target_depth,
        target_summary_path=args.target_summary,
        use_llm=not args.no_llm,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
