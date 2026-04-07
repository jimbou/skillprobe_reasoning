# Method

This document describes the technical method implemented in this repository. It corresponds to the proposal in [`proposal.md`](proposal.md) and maps each concept to the code that implements it.

## 1. Observable execution trace

A single run of the coding agent on a test case `(prompt, environment)` produces a trajectory of local steps:

```
τ = (u_1, u_2, ..., u_T)
```

Each local step `u_t` is an observable record containing:

| Field | Description | Source |
|-------|-------------|--------|
| `userText` | The user message that triggered the step | pi session |
| `thoughtBefore` | Agent reasoning before the tool call | pi session (thinking blocks) |
| `action` | Tool call: name, id, arguments | pi session (toolCall blocks) |
| `observation` | Tool output: text, error flag | pi session (toolResult messages) |
| `effects` | Environment delta: files added/removed/modified, git changes | env-snapshot extension |
| `thoughtAfter` | Agent reasoning after seeing the result | pi session |
| `finalText` | Agent text output after the step | pi session |

**Implementation:**
- `container_entry.py` runs inside Docker: creates a temp workdir, runs the setup script, invokes `pi` with the env-snapshot extension, copies session + workspace + diffs to `/output`
- `docker_execute.py` starts the container (`--rm --network=host`), then runs analysis locally:
  - `enrich_session.py` inserts environment diffs (from the extension) into the session stream
  - `extract_run_steps.py` converts the enriched session into canonical `u_t` objects
- Alternatively, `run_skill.py` does execution + analysis in one process (local mode, no Docker)

**Key design rule:** No hand-designed abstract state is maintained at runtime. The system only records what is directly observable.

## 2. Prefix summaries

For every prefix `τ_{≤t}` (steps 1 through t), the system generates a controlled natural-language summary:

```
σ_t = S(τ_{≤t})
```

Each summary is a structured JSON object with a fixed schema:

```json
{
  "objective": "what the agent is trying to determine",
  "conclusion": "what it concluded",
  "evidence": ["what observations led to that conclusion"],
  "next_action": "what it decided to do next",
  "prompt_environment_dependencies": ["what properties of the prompt/env caused this reasoning"],
  "raw_summary": "free-text NL summary following the template"
}
```

The `raw_summary` follows a controlled template:
> At this point, the agent is trying to determine ___. Based on ___, it concludes ___. Therefore it decides to ___. This reasoning appears to depend on ___ about the prompt/environment.

**Implementation:** `summarize_prefixes.py`
- With LLM: sends the prefix steps to the LLM with a structured output prompt
- Without LLM: heuristic that extracts tool name, error/success status, and environment changes

**Output:** `summaries.json` — a list of records, one per depth, each containing `{depth, stepId, summary, local_context}`.

## 3. Summary equivalence

Two summaries are judged equivalent when they represent the same local decision under comparable evidence. The proposal defines this as three conditions:

1. **Decision-equivalent:** same objective and conclusion
2. **Evidence-equivalent:** same tool call, same error/success state
3. **Continuation-equivalent:** similar environment effects

The compared object is not the summary alone but the augmented pair:

```
Σ_t = (σ_t, Γ_t)
```

where `Γ_t` is the local trace context: tool call, observation, effects, reasoning.

**Implementation:** `summary_tree.py` → `summaries_equivalent()`
- With LLM: sends both `(summary, local_context)` pairs to the LLM, which returns `{equivalent, confidence, decision_equivalent, evidence_equivalent, continuation_equivalent, explanation}`
- Without LLM: weighted heuristic score:
  - 50% weight: summary field matches (objective, conclusion, next_action)
  - 30% weight: context matches (tool name, error state)
  - 20% weight: effect count matches (files added/removed/modified)
  - Threshold: ≥ 0.65 → equivalent

## 4. Summary tree

The tree stores prefix-summary equivalence classes. Each node represents a set of runs that made the same decision at the same depth, given equivalent earlier decisions.

```
Tree structure:
  root (depth 0)
  ├── node_A (depth 1): "agent reads README" [visits=5, fail=1]
  │   ├── node_B (depth 2): "agent runs tests" [visits=3]
  │   │   └── ...
  │   └── node_C (depth 2): "agent edits config" [visits=2]
  └── node_D (depth 1): "agent lists files" [visits=2]
      └── ...
```

**Insertion algorithm** (for a new run with summaries `σ_1, ..., σ_T`):

```
current = root
for each σ_t:
    match = find child of current where (child.summary, child.context) ≡ (σ_t, Γ_t)
    if match exists:
        merge into match (increment visits, add run_id)
    else:
        create new child node with σ_t as representative
    current = matched or new node
```

Each node tracks:
- `representative`: the summary that defines this equivalence class
- `local_context`: the trace context for evidence comparison
- `visits`: how many runs passed through this node
- `run_ids`: which runs
- `verdict_counts`: how many pass/fail/inconclusive outcomes
- `children`: child node IDs

**Implementation:** `summary_tree.py` → `SummaryTree`, `SummaryNode`, `insert_run()`

## 5. Frontier selection

The exploration loop needs to choose which tree node to explore next. A frontier node is scored by:

| Criterion | Score contribution | Intuition |
|-----------|-------------------|-----------|
| High failure rate | +3.0 × fail_rate | Frequent failures suggest interesting behavior |
| Underexplored | up to +2.0 | Many visits but few children → unexplored branches |
| Leaf node | +1.5 | Natural frontier — no continuations yet |
| Low visits | +1.0 | Rarely seen → worth investigating |
| Narrow trigger | +0.5 | Only 1–2 runs → possibly specific to a prompt/env feature |
| Deep node | −0.1 × depth | Prefer shallower nodes for broader coverage |

**Implementation:** `select_frontier.py` → `score_node()`, `select_frontier()`

## 6. Branch hypothesis

Given a frontier node at depth `k`, the system proposes an alternative summary `σ̂_k ≢ σ_k` that is plausible after the same prefix. Strategies:

- Negate the original conclusion
- Change the inferred cause
- Reuse a sibling summary from another run
- Ask the LLM for a plausible alternative decision

**Implementation:** `propose_divergent_test.py` → `propose_divergent_test()`
- With LLM: sends preserved prefix + current target summary → receives alternative summary + reasoning
- Without LLM: string-level inversion ("alternative to: {original conclusion}")

## 7. Concolic test synthesis

The core concolic objective: generate a new test case `(x', E')` such that:

- **Prefix preserved:** for all `i < k`, the new run's summary at depth `i` is equivalent to the original
- **Target flipped:** at depth `k`, the new run's summary matches the alternative `σ̂_k`

The system produces:
1. A new `prompt` (text mutation)
2. An `env_description` (what the environment should look like)
3. A concrete `setup.sh` script that realizes that environment in Docker

**Implementation:**
- `propose_divergent_test.py` → generates `{prompt, env_description, reasoning, confidence}`
- `generate_setup_script.py` → converts `env_description` into a bash setup script
  - With LLM: generates a full script that creates the directory structure, installs deps, sets up git state
  - Without LLM: minimal `git init` stub

## 8. Re-execution and validation

The new test case is executed in a fresh Docker container:
1. Container starts with `--rm --network=host`
2. Setup script (from step 7) prepares the environment in a temp workdir
3. `pi` runs with `--skill <path>` and the synthesized prompt
4. Session, workspace, and diffs are copied to `/output`
5. Container exits and is auto-removed
6. Analysis (enrich → extract → summarize) runs locally on the host

Validation checks:
1. **Prefix preservation:** are the new summaries at depths 1..k-1 equivalent to the originals?
2. **Target divergence:** is the new summary at depth k different from the original?
3. **Final artifact:** does the produced code pass correctness checks?

**Implementation:**
- `docker_execute.py` → `docker_execute()`: runs the agent in Docker, then analyzes locally
- `validate_branch.py` → `validate_branch()`: checks prefix + divergence
  - With LLM: semantic comparison
  - Without LLM: structural similarity scoring (threshold 0.6)
- `verify_execution.py` → `verify_run()`: runs shell commands and judges the artifact

## 9. Iterative exploration loop

The full loop ties everything together:

```
                    ┌─────────────────────────────────┐
                    │                                  │
                    ▼                                  │
  select_frontier(tree)                               │
        │                                             │
        ▼                                             │
  propose_divergent_test(summaries, target_depth)     │
        │                                             │
        ▼                                             │
  generate_setup_script(prompt, env_description)      │
        │                                             │
        ▼                                             │
  docker_execute / run_skill (execute the agent)      │
        │                                             │
        ▼                                             │
  validate_branch(original, new, target_depth)        │
        │                                             │
        ▼                                             │
  insert_run(tree, new_summaries)                     │
        │                                             │
        ▼                                             │
  verify_execution(run_bundle)                        │
        │                                             │
        └─────────────────────────────────────────────┘
```

**Implementation:** `explore.py` → `explore()`, `run_one_iteration()`

Each iteration produces:
- `divergent_test_proposal.json` — the proposed alternative
- `setup.sh` — the generated environment script
- `validation.json` — prefix preservation + divergence result
- `iteration_result.json` — full iteration metadata
- `run/` — the complete run bundle

The loop stops when:
- `max_iterations` is reached, or
- no more frontier nodes are available

## 10. Evaluation

The system produces two kinds of output:

### Structural exploration metrics
- Number of unique tree nodes (summary equivalence classes)
- Number of unique divergences discovered
- Maximum tree depth reached
- Number of successful prefix-preserving flips
- Tree branching factor distribution

### Behavioral metrics
- Pass/fail/inconclusive verdict distribution
- Unique failure modes
- Failures per iteration
- Valid branch rate (prefix preserved AND target diverged)

These are recorded in `exploration_summary.json` and in per-node `verdict_counts` within the tree.

## Data flow

```
(prompt, setup.sh, skill)
    │
    ▼
┌───────────────────── Docker container (--rm --network=host) ─────────┐
│  container_entry.py                                                  │
│    ├─ mkdtemp → /tmp/skillprobe-work-xxx                             │
│    ├─ bash setup.sh                                                  │
│    ├─ pi --skill /input/skill -e env-snapshot.ts -p "prompt"         │
│    └─ copy → /output: raw.jsonl, sessions/, workspace/, diffs/       │
└──────────────────────────────────────────────────────────────────────┘
    │
    ▼  (container exits, host continues)
docker_execute.py (local analysis)
    ├─ enrich_session ──► raw.enriched.jsonl
    ├─ extract_run_steps ──► raw.enriched.steps.json
    ├─ summarize_prefixes ──► summaries.json
    └─ write run.json
              │
              ▼
        summary_tree.insert ──► summary_tree.json
                                    │
                                    ▼
                              select_frontier
                                    │
                                    ▼
                              propose_divergent_test
                                    │
                                    ▼
                              generate_setup_script ──► new setup.sh
                                    │
                                    ▼
                              docker_execute ──► new run ──► (loop back to insert)
```
