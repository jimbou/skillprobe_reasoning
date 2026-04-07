"""Iterative exploration loop (proposal steps 6–11).

Pipeline per iteration:
  1. select frontier node from summary tree
  2. propose alternative summary at that node
  3. synthesize (prompt, env_description)
  4. generate a Docker setup script from the env_description
  5. re-execute the skill in Docker
  6. validate: prefix preserved? target diverged?
  7. insert new run back into the tree
  8. run final verification
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from generate_setup_script import generate_setup_script
from propose_divergent_test import propose_divergent_test
from run_bundle import read_json, write_json
from select_frontier import select_frontier
from summary_tree import SummaryTree, insert_run, print_tree
from validate_branch import validate_branch


def _log(msg: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print(f"[explore {ts}] {msg}")


def run_one_iteration(
    tree: SummaryTree,
    tree_path: str,
    base_summaries_path: str,
    output_root: str,
    iteration: int,
    skill_path: Optional[str] = None,
    skill_cmd: Optional[str] = None,
    image: str = "summary-probe:latest",
    model: str = "closeai/glm-5",
    base_setup_path: Optional[str] = None,
    use_llm: bool = True,
    use_docker: bool = True,
    explored_nodes: Optional[List[str]] = None,
    artifact_root: Optional[str] = None,
    artifact_group: Optional[str] = None,
) -> Dict[str, Any]:
    """Run one exploration iteration. Returns a result dict."""
    iter_dir = Path(output_root) / f"iter_{iteration:03d}"
    iter_dir.mkdir(parents=True, exist_ok=True)

    # Step 1: Select frontier node
    _log(f"iteration {iteration}: selecting frontier node")
    frontiers = select_frontier(tree, top_k=3, exclude_node_ids=explored_nodes)
    if not frontiers:
        _log("no frontier nodes available — tree may be fully explored")
        return {"iteration": iteration, "status": "no_frontier", "node_id": None}

    target = frontiers[0]
    node_id = target["node_id"]
    target_depth = target["depth"]
    _log(f"selected node {node_id} at depth {target_depth} (score={target['score']})")
    selected_path_records = tree.summary_path_records(node_id)
    selected_summaries_path = str(iter_dir / "selected_path_summaries.json")
    write_json(selected_summaries_path, selected_path_records)

    # Step 2+3: Propose divergent test
    _log("proposing divergent test case")
    proposal_path = propose_divergent_test(
        summaries_file=selected_summaries_path,
        target_depth=target_depth,
        out_file=str(iter_dir / "divergent_test_proposal.json"),
        use_llm=use_llm,
    )
    proposal = read_json(proposal_path)
    test_prompt = proposal.get("proposal", {}).get("prompt", "")
    env_desc = proposal.get("proposal", {}).get("env_description", "")

    if not test_prompt:
        _log("WARNING: proposal produced empty prompt, using base prompt")
        test_prompt = "Inspect and work with the provided repository."

    # Step 4: Generate setup script
    _log("generating setup script from env_description")
    base_setup = None
    if base_setup_path:
        base_setup = Path(base_setup_path).read_text(encoding="utf-8")
    setup_path = generate_setup_script(
        prompt=test_prompt,
        env_description=env_desc,
        out_file=str(iter_dir / "setup.sh"),
        base_setup=base_setup,
        use_llm=use_llm,
    )
    os.chmod(setup_path, 0o755)

    # Step 5: Re-execute
    run_dir = str(iter_dir / "run")
    if use_docker:
        _log("executing skill in Docker")
        from docker_execute import docker_execute as _docker_run
        try:
            _docker_run(
                prompt=test_prompt,
                setup_script=setup_path,
                output_dir=run_dir,
                skill_path=skill_path,
                image=image,
                model=model,
                archive_root=artifact_root,
                archive_group=artifact_group,
                archive_name=f"iter_{iteration:03d}_docker_session",
                no_llm=not use_llm,
            )
        except SystemExit:
            _log("Docker execution failed (no raw.jsonl)")
            return {
                "iteration": iteration,
                "status": "execution_failed",
                "node_id": node_id,
                "target_depth": target_depth,
            }
    else:
        _log("executing skill locally")
        from run_skill import run_skill
        try:
            run_skill(
                prompt=test_prompt,
                output_dir=run_dir,
                model=model,
                skill_path=skill_path,
                skill_cmd=skill_cmd,
                no_llm=not use_llm,
            )
        except Exception as exc:
            _log(f"local execution failed: {exc}")
            return {
                "iteration": iteration,
                "status": "execution_failed",
                "node_id": node_id,
                "target_depth": target_depth,
            }

    # Check that the run produced summaries
    new_summaries_path = str(Path(run_dir) / "summaries.json")
    new_run_bundle_path = str(Path(run_dir) / "run.json")
    if not Path(new_summaries_path).exists():
        _log("run did not produce summaries.json")
        return {
            "iteration": iteration,
            "status": "no_summaries",
            "node_id": node_id,
            "target_depth": target_depth,
        }

    # Step 6: Validate branch
    _log("validating branch: prefix preservation + target divergence")
    target_summary_path = str(iter_dir / "target_summary.json")
    write_json(target_summary_path, proposal.get("target_summary", {}))

    validation = validate_branch(
        original_summaries_path=selected_summaries_path,
        new_summaries_path=new_summaries_path,
        target_depth=target_depth,
        target_summary_path=target_summary_path,
        use_llm=use_llm,
    )
    write_json(str(iter_dir / "validation.json"), validation)
    _log(f"validation: valid_branch={validation['valid_branch_test']}")

    # Step 7: Insert into tree
    _log("inserting new run into summary tree")
    new_summaries = read_json(new_summaries_path)
    new_bundle = read_json(new_run_bundle_path) if Path(new_run_bundle_path).exists() else {}
    run_id = new_bundle.get("run_id", f"iter_{iteration:03d}")

    # Determine verdict
    verdict = new_bundle.get("metadata", {}).get("verification", {}).get("verdict")

    # Step 8: Run verification if workspace exists
    workspace_dir = str(Path(run_dir) / "workspace")
    if Path(workspace_dir).exists():
        _log("running final verification")
        from verify_execution import verify_run
        try:
            ver_result = verify_run(
                run_bundle_path=new_run_bundle_path,
                workspace_dir=workspace_dir,
                use_llm=use_llm,
            )
            verdict = ver_result.get("verdict", verdict)
        except Exception as exc:
            _log(f"verification failed: {exc}")

    if use_docker and artifact_root and artifact_group:
        from docker_execute import archive_run_directory, archived_bundle_dict
        archive_path = archive_run_directory(
            source_dir=run_dir,
            archive_root=artifact_root,
            archive_group=artifact_group,
            archive_name=f"iter_{iteration:03d}_docker_session",
        )
        if Path(new_run_bundle_path).exists():
            from run_bundle import RunBundle

            refreshed = RunBundle.load(new_run_bundle_path)
            refreshed.metadata["artifact_archive_dir"] = str(archive_path)
            refreshed.save(new_run_bundle_path)
            refreshed_bundle = archived_bundle_dict(refreshed, run_dir, archive_path)
            write_json(str(archive_path / "run.json"), refreshed_bundle)

    path_in_tree = insert_run(
        tree, new_summaries, run_id=run_id, verdict=verdict, use_llm=use_llm
    )
    tree.save(tree_path)

    result = {
        "iteration": iteration,
        "status": "completed",
        "node_id": node_id,
        "target_depth": target_depth,
        "valid_branch": validation["valid_branch_test"],
        "prefix_preserved": validation["prefix_preservation"].get("preserved", False),
        "target_diverged": validation["target_divergence"].get("diverged", False),
        "verdict": verdict,
        "run_id": run_id,
        "tree_path": path_in_tree,
        "proposal_path": proposal_path,
        "run_dir": run_dir,
    }
    write_json(str(iter_dir / "iteration_result.json"), result)
    return result


def explore(
    tree_path: str,
    base_summaries_path: str,
    output_root: str,
    max_iterations: int = 10,
    skill_path: Optional[str] = None,
    skill_cmd: Optional[str] = None,
    image: str = "summary-probe:latest",
    model: str = "closeai/glm-5",
    base_setup_path: Optional[str] = None,
    use_llm: bool = True,
    use_docker: bool = True,
    artifact_root: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Run the iterative exploration loop."""
    tree = SummaryTree.load(tree_path) if Path(tree_path).exists() else SummaryTree()
    explored_nodes: List[str] = []
    results: List[Dict[str, Any]] = []
    artifact_group = None
    if use_docker:
        artifact_group = f"explore_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"

    for iteration in range(1, max_iterations + 1):
        _log(f"=== iteration {iteration}/{max_iterations} ===")

        result = run_one_iteration(
            tree=tree,
            tree_path=tree_path,
            base_summaries_path=base_summaries_path,
            output_root=output_root,
            iteration=iteration,
            skill_path=skill_path,
            skill_cmd=skill_cmd,
            image=image,
            model=model,
            base_setup_path=base_setup_path,
            use_llm=use_llm,
            use_docker=use_docker,
            explored_nodes=explored_nodes,
            artifact_root=artifact_root,
            artifact_group=artifact_group,
        )
        results.append(result)

        if result.get("node_id"):
            explored_nodes.append(result["node_id"])

        if result["status"] == "no_frontier":
            _log("stopping: no more frontier nodes")
            break

        _log(f"iteration {iteration} done: {result['status']}")

    # Final summary
    _log("=== exploration summary ===")
    completed = [r for r in results if r["status"] == "completed"]
    valid_branches = [r for r in completed if r.get("valid_branch")]
    _log(f"iterations: {len(results)}")
    _log(f"completed: {len(completed)}")
    _log(f"valid branches: {len(valid_branches)}")
    _log(f"tree nodes: {len(tree.nodes)}")

    print_tree(tree)

    summary_path = str(Path(output_root) / "exploration_summary.json")
    write_json(summary_path, {
        "total_iterations": len(results),
        "completed": len(completed),
        "valid_branches": len(valid_branches),
        "tree_nodes": len(tree.nodes),
        "results": results,
    })
    return results


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the iterative summary-tree exploration loop."
    )
    parser.add_argument("--tree", required=True, help="Path to summary_tree.json (created if missing)")
    parser.add_argument("--base-summaries", required=True, help="Path to initial run's summaries.json")
    parser.add_argument("--output-dir", required=True, help="Root directory for iteration outputs")
    parser.add_argument("--max-iterations", type=int, default=10)
    parser.add_argument("--skill", help="Skill path to pass to pi")
    parser.add_argument("--skill-cmd", help="Skill command to pass to pi")
    parser.add_argument("--image", default="summary-probe:latest")
    parser.add_argument("--model", default="closeai/glm-5")
    parser.add_argument("--base-setup", help="Path to base setup script to modify for new tests")
    parser.add_argument("--artifact-root", help="Repo-local directory for archived Docker execution copies")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--local", action="store_true", help="Run locally instead of in Docker")
    args = parser.parse_args()

    explore(
        tree_path=args.tree,
        base_summaries_path=args.base_summaries,
        output_root=args.output_dir,
        max_iterations=args.max_iterations,
        skill_path=args.skill,
        skill_cmd=args.skill_cmd,
        image=args.image,
        model=args.model,
        base_setup_path=args.base_setup,
        use_llm=not args.no_llm,
        use_docker=not args.local,
        artifact_root=args.artifact_root,
    )


if __name__ == "__main__":
    main()
