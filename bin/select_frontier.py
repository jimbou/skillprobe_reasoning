from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run_bundle import read_json
from summary_tree import SummaryTree


def score_node(tree: SummaryTree, node_id: str) -> Tuple[float, Dict[str, Any]]:
    """Score a node for exploration priority.

    Higher score = more interesting to explore next.
    Criteria from the proposal (step 6):
      - frequent but leads to failures
      - underexplored (few children relative to visits)
      - near a correctness violation
      - narrow set of prompt/environment triggers
    """
    node = tree.nodes[node_id]
    if node.depth == 0:
        return 0.0, {"reason": "root node"}

    score = 0.0
    reasons: List[str] = []

    # Failure rate: nodes where runs often fail are interesting
    total_verdicts = sum(node.verdict_counts.values())
    fail_count = node.verdict_counts.get("fail", 0)
    if total_verdicts > 0:
        fail_rate = fail_count / total_verdicts
        score += fail_rate * 3.0
        if fail_rate > 0.3:
            reasons.append(f"high failure rate ({fail_rate:.0%})")

    # Underexploration: few children relative to visits means unexplored branching
    child_count = len(node.children)
    if node.visits > 0 and child_count <= 1:
        underexplore_score = min(node.visits / 5.0, 2.0)
        score += underexplore_score
        reasons.append(f"underexplored ({node.visits} visits, {child_count} children)")

    # Leaf bonus: leaf nodes are natural frontiers
    if child_count == 0:
        score += 1.5
        reasons.append("leaf node")

    # Depth penalty: prefer shallower nodes for broader coverage
    score -= node.depth * 0.1

    # Low visit bonus: nodes seen rarely deserve more exploration
    if node.visits <= 2:
        score += 1.0
        reasons.append(f"low visits ({node.visits})")

    # Narrow trigger: few distinct runs passing through suggests specificity
    if 1 <= len(node.run_ids) <= 2:
        score += 0.5
        reasons.append(f"narrow trigger ({len(node.run_ids)} runs)")

    return score, {"reasons": reasons, "score": score}


def select_frontier(
    tree: SummaryTree,
    top_k: int = 5,
    min_depth: int = 1,
    exclude_node_ids: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """Select the top-k frontier nodes for exploration."""
    excluded = set(exclude_node_ids or [])
    candidates: List[Tuple[float, str, Dict[str, Any]]] = []

    for node_id, node in tree.nodes.items():
        if node_id in excluded:
            continue
        if node.depth < min_depth:
            continue
        score, info = score_node(tree, node_id)
        candidates.append((score, node_id, info))

    candidates.sort(key=lambda x: x[0], reverse=True)

    results = []
    for score, node_id, info in candidates[:top_k]:
        node = tree.nodes[node_id]
        results.append({
            "node_id": node_id,
            "depth": node.depth,
            "score": round(score, 3),
            "visits": node.visits,
            "children": len(node.children),
            "verdict_counts": node.verdict_counts,
            "representative_conclusion": node.representative.get("conclusion", ""),
            "info": info,
        })
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Select frontier nodes from a summary tree for exploration.")
    parser.add_argument("--tree", required=True)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--min-depth", type=int, default=1)
    args = parser.parse_args()

    tree = SummaryTree.load(args.tree)
    results = select_frontier(tree, top_k=args.top_k, min_depth=args.min_depth)
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
