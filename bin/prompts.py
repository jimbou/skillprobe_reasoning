from __future__ import annotations

import json
from typing import Any, Dict, List


def _json_block(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def prefix_summary_prompt(prefix_steps: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "You summarize a prefix of an agent run into a controlled local decision summary. "
                "Return JSON with keys: objective, conclusion, evidence, next_action, "
                "prompt_environment_dependencies, raw_summary. "
                "Keep evidence and dependencies concise arrays of strings."
            ),
        },
        {
            "role": "user",
            "content": (
                "Summarize this run prefix.\n\n"
                f"{_json_block(prefix_steps)}"
            ),
        },
    ]


def summary_equivalence_prompt(
    left: Dict[str, Any],
    right: Dict[str, Any],
) -> List[Dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "Decide whether two local prefix summaries are equivalent under the new summary-tree method. "
                "Return JSON with keys: equivalent, confidence, decision_equivalent, "
                "evidence_equivalent, continuation_equivalent, explanation."
            ),
        },
        {
            "role": "user",
            "content": (
                "Compare these two summary-context objects.\n\n"
                f"LEFT:\n{_json_block(left)}\n\nRIGHT:\n{_json_block(right)}"
            ),
        },
    ]


def alternative_summary_prompt(
    preserved_prefix: List[Dict[str, Any]],
    target_summary: Dict[str, Any],
) -> List[Dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "Propose a plausible alternative summary for the next decision after a preserved prefix. "
                "Return JSON with keys: objective, conclusion, evidence, next_action, "
                "prompt_environment_dependencies, raw_summary, rationale."
            ),
        },
        {
            "role": "user",
            "content": (
                "The run should preserve this summary prefix, then diverge at the next decision.\n\n"
                f"PRESERVED PREFIX:\n{_json_block(preserved_prefix)}\n\n"
                f"CURRENT TARGET SUMMARY:\n{_json_block(target_summary)}"
            ),
        },
    ]


def divergent_test_prompt(
    preserved_prefix: List[Dict[str, Any]],
    target_summary: Dict[str, Any],
    local_context: Dict[str, Any],
) -> List[Dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "Generate a new test case that preserves the earlier prefix summaries and causes "
                "the target summary to occur at the chosen point. Return JSON with keys: "
                "prompt, env_description, reasoning, confidence."
            ),
        },
        {
            "role": "user",
            "content": (
                f"PRESERVED PREFIX:\n{_json_block(preserved_prefix)}\n\n"
                f"TARGET SUMMARY:\n{_json_block(target_summary)}\n\n"
                f"LOCAL CONTEXT:\n{_json_block(local_context)}"
            ),
        },
    ]


def prefix_preservation_prompt(
    expected_prefix: List[Dict[str, Any]],
    actual_prefix: List[Dict[str, Any]],
) -> List[Dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "Check whether an actual run preserved the intended prefix summaries. "
                "Return JSON with keys: preserved, first_mismatch_depth, explanation."
            ),
        },
        {
            "role": "user",
            "content": (
                f"EXPECTED PREFIX:\n{_json_block(expected_prefix)}\n\n"
                f"ACTUAL PREFIX:\n{_json_block(actual_prefix)}"
            ),
        },
    ]


def target_divergence_prompt(
    original_summary: Dict[str, Any],
    target_summary: Dict[str, Any],
    actual_summary: Dict[str, Any],
) -> List[Dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "Check whether the actual summary diverged from the original and matches the target alternative. "
                "Return JSON with keys: diverged, matched_target, explanation."
            ),
        },
        {
            "role": "user",
            "content": (
                f"ORIGINAL:\n{_json_block(original_summary)}\n\n"
                f"TARGET:\n{_json_block(target_summary)}\n\n"
                f"ACTUAL:\n{_json_block(actual_summary)}"
            ),
        },
    ]


def verification_judgment_prompt(
    prompt: str,
    final_checks: List[Dict[str, Any]],
    final_text: str,
) -> List[Dict[str, str]]:
    return [
        {
            "role": "system",
            "content": (
                "Judge whether a run produced an acceptable final artifact. "
                "Return JSON with keys: verdict, confidence, summary, issues."
            ),
        },
        {
            "role": "user",
            "content": (
                f"PROMPT:\n{prompt}\n\n"
                f"CHECK RESULTS:\n{_json_block(final_checks)}\n\n"
                f"FINAL RESPONSE:\n{final_text}"
            ),
        },
    ]
