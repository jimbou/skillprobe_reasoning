from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_client import chat_completion_json
from prompts import summary_equivalence_prompt
from run_bundle import read_json, stable_hash, write_json


@dataclass
class SummaryNode:
    node_id: str
    depth: int
    representative: Dict[str, Any]
    local_context: Dict[str, Any]
    parent_id: Optional[str] = None
    children: List[str] = field(default_factory=list)
    visits: int = 0
    run_ids: List[str] = field(default_factory=list)
    verdict_counts: Dict[str, int] = field(default_factory=dict)


@dataclass
class SummaryTree:
    root_id: str = "root"
    nodes: Dict[str, SummaryNode] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.root_id not in self.nodes:
            self.nodes[self.root_id] = SummaryNode(
                node_id=self.root_id,
                depth=0,
                representative={},
                local_context={},
            )

    def save(self, path: str | Path) -> None:
        payload = {
            "root_id": self.root_id,
            "nodes": {node_id: asdict(node) for node_id, node in self.nodes.items()},
        }
        write_json(path, payload)

    @staticmethod
    def load(path: str | Path) -> "SummaryTree":
        data = read_json(path)
        nodes = {
            node_id: SummaryNode(**node_data)
            for node_id, node_data in data.get("nodes", {}).items()
        }
        return SummaryTree(root_id=data.get("root_id", "root"), nodes=nodes)

    def _parent_id(self, node_id: str) -> Optional[str]:
        node = self.nodes[node_id]
        if node.parent_id is not None:
            return node.parent_id
        for candidate_id, candidate in self.nodes.items():
            if node_id in candidate.children:
                return candidate_id
        return None

    def summary_path_records(self, node_id: str) -> List[Dict[str, Any]]:
        if node_id not in self.nodes:
            raise KeyError(f"unknown node_id: {node_id}")

        path_ids: List[str] = []
        current_id: Optional[str] = node_id
        while current_id and current_id != self.root_id:
            path_ids.append(current_id)
            current_id = self._parent_id(current_id)
        path_ids.reverse()

        records: List[Dict[str, Any]] = []
        for current_id in path_ids:
            node = self.nodes[current_id]
            records.append(
                {
                    "depth": node.depth,
                    "summary": node.representative,
                    "local_context": node.local_context,
                }
            )
        return records


def heuristic_equivalence(left: Dict[str, Any], right: Dict[str, Any]) -> Tuple[bool, float, str]:
    """Check equivalence using both summary fields and local context (Σ_t = (σ_t, Γ_t))."""
    left_summary = left.get("summary", {})
    right_summary = right.get("summary", {})

    # Decision equivalence: same objective and conclusion
    summary_keys = ("objective", "conclusion", "next_action")
    summary_matches = sum(1 for key in summary_keys if left_summary.get(key) == right_summary.get(key))

    # Evidence equivalence: same tool and similar observation
    left_ctx = left.get("local_context") or {}
    right_ctx = right.get("local_context") or {}
    left_tool = (left_ctx.get("action") or {}).get("name")
    right_tool = (right_ctx.get("action") or {}).get("name")
    tool_match = 1.0 if left_tool == right_tool else 0.0

    left_error = (left_ctx.get("observation") or {}).get("isError", False)
    right_error = (right_ctx.get("observation") or {}).get("isError", False)
    error_match = 1.0 if left_error == right_error else 0.0

    # Continuation equivalence: similar environment effects
    left_effects = left_ctx.get("effects") or {}
    right_effects = right_ctx.get("effects") or {}
    left_counts = left_effects.get("counts", {})
    right_counts = right_effects.get("counts", {})
    effect_match = 1.0 if (
        left_counts.get("added", 0) == right_counts.get("added", 0)
        and left_counts.get("removed", 0) == right_counts.get("removed", 0)
        and left_counts.get("modified", 0) == right_counts.get("modified", 0)
    ) else 0.0

    # Weighted score: summary fields (0.5), tool+error (0.3), effects (0.2)
    summary_score = summary_matches / len(summary_keys)
    context_score = (tool_match + error_match) / 2.0
    score = summary_score * 0.5 + context_score * 0.3 + effect_match * 0.2

    reasons = []
    if summary_score < 1.0:
        reasons.append(f"summary {summary_score:.0%}")
    if context_score < 1.0:
        reasons.append(f"context {context_score:.0%}")
    if effect_match < 1.0:
        reasons.append("different effects")
    explanation = "heuristic Σ_t comparison" + (f" ({', '.join(reasons)})" if reasons else "")

    return score >= 0.65, score, explanation


def summaries_equivalent(left: Dict[str, Any], right: Dict[str, Any], use_llm: bool = True) -> Tuple[bool, float, str]:
    if use_llm:
        try:
            result = chat_completion_json(summary_equivalence_prompt(left, right))
            return (
                bool(result.get("equivalent", False)),
                float(result.get("confidence", 0.0)),
                result.get("explanation", ""),
            )
        except Exception as exc:
            print(f"[summary_tree] LLM equivalence failed, falling back to heuristic: {exc}")
    return heuristic_equivalence(left, right)


def find_matching_child(
    tree: SummaryTree,
    parent_id: str,
    record: Dict[str, Any],
    use_llm: bool = True,
) -> Optional[str]:
    parent = tree.nodes[parent_id]
    for child_id in parent.children:
        child = tree.nodes[child_id]
        equivalent, _, _ = summaries_equivalent(
            {
                "summary": child.representative,
                "local_context": child.local_context,
            },
            record,
            use_llm=use_llm,
        )
        if equivalent:
            return child_id
    return None


def insert_run(
    tree: SummaryTree,
    summary_records: List[Dict[str, Any]],
    run_id: str,
    verdict: Optional[str] = None,
    use_llm: bool = True,
) -> List[str]:
    path = [tree.root_id]
    parent_id = tree.root_id
    for record in summary_records:
        child_id = find_matching_child(tree, parent_id, record, use_llm=use_llm)
        if child_id is None:
            child_id = "node_" + stable_hash(
                {
                    "parent": parent_id,
                    "depth": record["depth"],
                    "summary": record["summary"],
                }
            )
            tree.nodes[child_id] = SummaryNode(
                node_id=child_id,
                depth=record["depth"],
                representative=record["summary"],
                local_context=record["local_context"],
                parent_id=parent_id,
            )
            tree.nodes[parent_id].children.append(child_id)

        node = tree.nodes[child_id]
        node.visits += 1
        if run_id not in node.run_ids:
            node.run_ids.append(run_id)
        if verdict:
            node.verdict_counts[verdict] = node.verdict_counts.get(verdict, 0) + 1

        parent_id = child_id
        path.append(child_id)
    return path


def print_tree(tree: SummaryTree, node_id: str = "root", indent: int = 0) -> None:
    node = tree.nodes[node_id]
    label = "ROOT" if node_id == tree.root_id else node.representative.get("conclusion", "(no conclusion)")
    print(f"{'  ' * indent}- {node_id} depth={node.depth} visits={node.visits} {label}")
    for child_id in node.children:
        print_tree(tree, child_id, indent + 1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Create and maintain a summary tree.")
    sub = parser.add_subparsers(dest="command")

    insert_parser = sub.add_parser("insert")
    insert_parser.add_argument("--tree", required=True)
    insert_parser.add_argument("--summaries", required=True)
    insert_parser.add_argument("--run-bundle", required=True)
    insert_parser.add_argument("--verdict")
    insert_parser.add_argument("--no-llm", action="store_true")

    print_parser = sub.add_parser("print")
    print_parser.add_argument("--tree", required=True)

    args = parser.parse_args()
    if args.command == "insert":
        tree_path = Path(args.tree)
        tree = SummaryTree.load(tree_path) if tree_path.exists() else SummaryTree()
        summaries = read_json(args.summaries)
        bundle = read_json(args.run_bundle)
        verdict = args.verdict or bundle.get("metadata", {}).get("verification", {}).get("verdict")
        path = insert_run(tree, summaries, run_id=bundle["run_id"], verdict=verdict, use_llm=not args.no_llm)
        tree.save(tree_path)
        print(json.dumps({"tree": str(tree_path), "path": path}, ensure_ascii=False, indent=2))
    elif args.command == "print":
        tree = SummaryTree.load(args.tree)
        print_tree(tree)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
