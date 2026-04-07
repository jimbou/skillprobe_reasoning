from __future__ import annotations

import argparse
import glob
import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List


def load_diffs(diff_dir: str) -> Dict[str, Dict[str, Any]]:
    diffs: Dict[str, Dict[str, Any]] = {}
    for path in glob.glob(os.path.join(diff_dir, "diff-*.json")):
        with open(path, "r", encoding="utf-8") as handle:
            diff = json.load(handle)
        tool_call_id = Path(path).stem[len("diff-") :]
        diffs[tool_call_id] = diff
    return diffs


def load_entries(session_file: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    with open(session_file, "r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                entries.append(json.loads(line))
    return entries


def summarize_diff(diff: Dict[str, Any]) -> str:
    added = diff.get("filesAdded", [])
    removed = diff.get("filesRemoved", [])
    modified = diff.get("filesModified", [])
    changed = added + removed + modified
    if added and not removed and not modified:
        return f"Added {', '.join(added[:3])}"
    if removed and not added and not modified:
        return f"Removed {', '.join(removed[:3])}"
    if modified and not added and not removed:
        return f"Modified {', '.join(modified[:3])}"
    if changed:
        return f"Changed {len(changed)} file(s): {', '.join(changed[:3])}"
    return "No file changes"


def enrich_session(session_file: str, diff_dir: str, out_file: str | None = None) -> str:
    entries = load_entries(session_file)
    diffs = load_diffs(diff_dir)
    enriched: List[Dict[str, Any]] = []

    for entry in entries:
        enriched.append(entry)
        if entry.get("type") != "message":
            continue
        msg = entry.get("message", {})
        if msg.get("role") != "toolResult":
            continue
        tool_call_id = msg.get("toolCallId")
        if tool_call_id not in diffs:
            continue

        diff = diffs[tool_call_id]
        files_added = diff.get("filesAdded", [])
        files_removed = diff.get("filesRemoved", [])
        files_modified = diff.get("filesModified", [])
        diff_entry = {
            "type": "state_diff",
            "id": f"diff-{tool_call_id}",
            "parentId": entry["id"],
            "timestamp": entry.get("timestamp"),
            "toolCallId": tool_call_id,
            "toolName": diff.get("toolName"),
            "cwd": diff.get("cwd"),
            "command": diff.get("command", ""),
            "summary": summarize_diff(diff),
            "counts": {
                "added": len(files_added),
                "removed": len(files_removed),
                "modified": len(files_modified),
            },
            "filesAdded": files_added,
            "filesRemoved": files_removed,
            "filesModified": files_modified,
            "gitChanged": diff.get("gitChanged", False),
            "envChanged": diff.get("envChanged", False),
            "git": diff.get("git"),
            "env": diff.get("env"),
        }
        enriched.append(diff_entry)

    diff_ids_by_tool_call: Dict[str, str] = {}
    for entry in enriched:
        if entry.get("type") == "state_diff":
            diff_ids_by_tool_call[entry["toolCallId"]] = entry["id"]

    rewired: List[Dict[str, Any]] = []
    for entry in enriched:
        candidate = deepcopy(entry)
        if (
            candidate.get("type") == "message"
            and candidate.get("message", {}).get("role") == "assistant"
        ):
            parent_id = candidate.get("parentId")
            parent = None
            for e in enriched:
                if e.get("id") == parent_id:
                    parent = e
                    break
            if parent is not None:
                parent_tool_call_id = None
                if parent.get("type") == "message" and parent.get("message", {}).get("role") == "toolResult":
                    parent_tool_call_id = parent.get("message", {}).get("toolCallId")
                elif parent.get("type") == "state_diff":
                    parent_tool_call_id = parent.get("toolCallId")
                if parent_tool_call_id and parent_tool_call_id in diff_ids_by_tool_call:
                    candidate["parentId"] = diff_ids_by_tool_call[parent_tool_call_id]
        rewired.append(candidate)

    output = out_file or session_file.replace(".jsonl", ".enriched.jsonl")
    with open(output, "w", encoding="utf-8") as handle:
        for entry in rewired:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="Attach run-scoped diffs to a raw session JSONL.")
    parser.add_argument("session_file")
    parser.add_argument("--diff-dir", required=True)
    parser.add_argument("--out")
    args = parser.parse_args()
    print(enrich_session(args.session_file, args.diff_dir, args.out))


if __name__ == "__main__":
    main()
