from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional


def load_entries(session_file: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    with open(session_file, "r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                entries.append(json.loads(line))
    return entries


def get_text_from_message(message_obj: Optional[Dict[str, Any]]) -> Optional[str]:
    if not message_obj:
        return None
    parts = []
    for chunk in message_obj.get("message", {}).get("content", []):
        if chunk.get("type") == "text":
            parts.append(chunk.get("text", ""))
    text = "\n".join(parts).strip()
    return text or None


def get_thinking_text(message_obj: Optional[Dict[str, Any]]) -> Optional[str]:
    if not message_obj:
        return None
    parts = []
    for chunk in message_obj.get("message", {}).get("content", []):
        if chunk.get("type") == "thinking":
            parts.append(chunk.get("thinking", ""))
    text = "\n".join(parts).strip()
    return text or None


def get_tool_call(message_obj: Dict[str, Any], tool_call_id: Optional[str]) -> Optional[Dict[str, Any]]:
    for chunk in message_obj.get("message", {}).get("content", []):
        if chunk.get("type") == "toolCall" and (tool_call_id is None or chunk.get("id") == tool_call_id):
            return {
                "id": chunk.get("id"),
                "name": chunk.get("name"),
                "arguments": chunk.get("arguments", {}),
            }
    return None


def empty_effects() -> Dict[str, Any]:
    return {
        "effectSummary": None,
        "counts": {"added": 0, "removed": 0, "modified": 0},
        "filesAdded": [],
        "filesRemoved": [],
        "filesModified": [],
        "gitChanged": False,
        "envChanged": False,
    }


def extract_steps(session_file: str, out_file: Optional[str] = None) -> str:
    entries = load_entries(session_file)
    by_id = {entry["id"]: entry for entry in entries if "id" in entry}

    provider = None
    model = None
    thinking_level = None
    cwd = None
    for entry in entries:
        if entry.get("type") == "session":
            cwd = entry.get("cwd")
        elif entry.get("type") == "model_change":
            provider = entry.get("provider")
            model = entry.get("modelId")
        elif entry.get("type") == "thinking_level_change":
            thinking_level = entry.get("thinkingLevel")

    steps: List[Dict[str, Any]] = []
    for entry in entries:
        if entry.get("type") != "message":
            continue
        message = entry.get("message", {})
        if message.get("role") != "toolResult":
            continue

        tool_call_id = message.get("toolCallId")
        assistant_before = by_id.get(entry.get("parentId"))
        if not assistant_before or assistant_before.get("message", {}).get("role") != "assistant":
            continue

        user_entry = by_id.get(assistant_before.get("parentId"))
        if user_entry and user_entry.get("message", {}).get("role") != "user":
            user_entry = None

        state_diff = None
        assistant_after = None
        for candidate in entries:
            if candidate.get("parentId") == entry.get("id") and candidate.get("type") == "state_diff":
                state_diff = candidate
                break

        if state_diff:
            for candidate in entries:
                if (
                    candidate.get("parentId") == state_diff.get("id")
                    and candidate.get("type") == "message"
                    and candidate.get("message", {}).get("role") == "assistant"
                ):
                    assistant_after = candidate
                    break
        else:
            for candidate in entries:
                if (
                    candidate.get("parentId") == entry.get("id")
                    and candidate.get("type") == "message"
                    and candidate.get("message", {}).get("role") == "assistant"
                ):
                    assistant_after = candidate
                    break

        effects = empty_effects()
        if state_diff:
            effects = {
                "effectSummary": state_diff.get("summary"),
                "counts": state_diff.get("counts", effects["counts"]),
                "filesAdded": state_diff.get("filesAdded", []),
                "filesRemoved": state_diff.get("filesRemoved", []),
                "filesModified": state_diff.get("filesModified", []),
                "gitChanged": state_diff.get("gitChanged", False),
                "envChanged": state_diff.get("envChanged", False),
            }

        steps.append(
            {
                "stepId": tool_call_id,
                "provider": provider,
                "model": model,
                "thinkingLevel": thinking_level,
                "cwd": cwd,
                "status": "tool_error" if message.get("isError", False) else "success",
                "userText": get_text_from_message(user_entry),
                "thoughtBefore": get_thinking_text(assistant_before),
                "action": get_tool_call(assistant_before, tool_call_id),
                "observation": {
                    "toolName": message.get("toolName"),
                    "isError": message.get("isError", False),
                    "rawText": get_text_from_message(entry),
                },
                "effects": effects,
                "thoughtAfter": get_thinking_text(assistant_after),
                "finalText": get_text_from_message(assistant_after),
                "timestamps": {
                    "user": user_entry.get("timestamp") if user_entry else None,
                    "assistantToolCall": assistant_before.get("timestamp"),
                    "toolResult": entry.get("timestamp"),
                    "assistantFollowup": assistant_after.get("timestamp") if assistant_after else None,
                },
            }
        )

    output = out_file or session_file.replace(".jsonl", ".steps.json")
    with open(output, "w", encoding="utf-8") as handle:
        json.dump(steps, handle, ensure_ascii=False, indent=2)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract canonical local steps from an enriched session.")
    parser.add_argument("session_file")
    parser.add_argument("--out")
    args = parser.parse_args()
    print(extract_steps(args.session_file, args.out))


if __name__ == "__main__":
    main()
