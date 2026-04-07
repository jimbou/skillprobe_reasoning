# Components

This file describes each module in the project and how they connect.

## Pipeline overview

```
Phase 1: Execute (in Docker)    Phase 2: Analyze (local)       Phase 3: Explore (orchestrated)
────────────────────────────    ────────────────────────────    ────────────────────────────────
container_entry.py              enrich_session.py              select_frontier.py
  ├─ setup.sh                   extract_run_steps.py           propose_divergent_test.py
  ├─ pi + env-snapshot.ts       summarize_prefixes.py          generate_setup_script.py
  └─ copy results → /output    summary_tree.py                validate_branch.py
                                verify_execution.py            explore.py (orchestrator)
docker_execute.py
  ├─ start container
  ├─ run analysis locally
  └─ write run.json
```

## Top-level files

### `models.json`

Model configuration for `pi`. Baked into the Docker image at `/home/agent/.pi/agent/models.json`. Defines available providers and models:

- `closeai` provider (via `api.openai-proxy.org`) with models: `deepseek-reasoner`, `gemini-2.5-pro`, `o4-mini`, `glm-5`, `qwen3.5-plus`
- `302ai` provider (via `api.302.ai`) with `deepseek-chat`

API keys are referenced by environment variable name (e.g. `CLOSE_API_KEY`), passed into the container via `-e`.

### `Dockerfile`

Container image definition. Provides:

- Node 20, Python 3, git, ripgrep, fd-find, curl, jq
- `pi` coding agent installed globally (`@mariozechner/pi-coding-agent@0.62.0`)
- `models.json` baked in at `/home/agent/.pi/agent/models.json`
- `env-snapshot.ts` extension at `/home/agent/.summary-probe/extensions/`
- Analysis scripts at `/home/agent/.summary-probe/bin/`
- Python venv with `openai` package

### `requirements.txt`

Python dependencies for the host-side analysis code. Currently: `openai>=1.30.0`.

## Infrastructure modules

### `bin/llm_client.py`

OpenAI-compatible API wrapper used by all LLM-dependent modules.

- `chat_completion(messages, model, response_format)` → string response
- `chat_completion_json(messages, model)` → parsed JSON dict (requests `json_object` response format, strips code fences as fallback)
- Retries on `APITimeoutError`, `RateLimitError`, `APIConnectionError` with exponential backoff (3 attempts)

Configuration via environment:
- `CLOSE_API_KEY` (required for LLM mode)
- `LLM_BASE_URL` (default: `https://api.openai-proxy.org/v1`)
- `LLM_MODEL` (default: `deepseek-chat`)

### `bin/prompts.py`

All LLM prompt templates in one place. Seven prompt families:

| Function | Purpose | Returns |
|----------|---------|---------|
| `prefix_summary_prompt` | Summarize a run prefix into structured JSON | `{objective, conclusion, evidence, next_action, prompt_environment_dependencies, raw_summary}` |
| `summary_equivalence_prompt` | Judge whether two `(summary, context)` pairs are equivalent | `{equivalent, confidence, decision_equivalent, evidence_equivalent, continuation_equivalent, explanation}` |
| `alternative_summary_prompt` | Propose a plausible alternative summary after a preserved prefix | same schema as summary + `rationale` |
| `divergent_test_prompt` | Generate a new `(prompt, env)` to achieve the alternative | `{prompt, env_description, reasoning, confidence}` |
| `prefix_preservation_prompt` | Check whether a new run preserved the intended prefix | `{preserved, first_mismatch_depth, explanation}` |
| `target_divergence_prompt` | Check whether the target summary actually diverged | `{diverged, matched_target, explanation}` |
| `verification_judgment_prompt` | Judge final artifact quality | `{verdict, confidence, summary, issues}` |

### `bin/run_bundle.py`

Data model for one execution.

- `RunBundle` dataclass: `run_id`, `prompt`, `model`, artifact paths, metadata
- `stable_hash(obj)` → deterministic 16-char hex hash
- `read_json(path)` / `write_json(path, data)` — JSON I/O helpers

The `run.json` file is the canonical record for a run. All downstream code reads artifact locations from it rather than scanning directories.

## Phase 1: Execution

### `bin/container_entry.py`

Entrypoint that runs inside the Docker container. Does only execution, no analysis.

Steps:
1. Create a temporary working directory (`mkdtemp`)
2. Run `setup.sh` in the workdir (logs output to `setup.stdout.txt`, records exit code)
3. Run `pi` with the env-snapshot extension, model flag, skill flag, and prompt in print mode
4. Copy artifacts to `/output`:
   - `raw.jsonl` — the session file produced by pi
   - `sessions/` — full pi sessions directory (backup)
   - `workspace/` — final state of the working directory (excluding `.git`)
   - `diffs/` — already written here by the extension (via `SUMMARY_PROBE_TRACE_DIR`)
   - `pi.stdout.txt`, `pi.exit_code`, `setup.stdout.txt`, `setup.exit_code`
   - `container_meta.json` — execution metadata

### `bin/docker_execute.py`

Host-side Docker wrapper. Starts a container, waits for it to finish, then runs analysis locally.

Container setup:
- `docker run --rm --network=host` (auto-remove, avoids VPN/proxy issues)
- Mounts: setup script → `/input/setup.sh` (ro), skill → `/input/skill` (ro), output dir → `/output` (rw)
- Passes `CLOSE_API_KEY` as environment variable
- No project code mounted — everything the container needs is baked into the image

After the container exits, runs locally:
1. `enrich_session` → `raw.enriched.jsonl`
2. `extract_steps` → `raw.enriched.steps.json`
3. `summarize_prefixes` → `summaries.json`
4. Writes `run.json` bundle

Returns: path to `run.json`

CLI: `python bin/docker_execute.py --prompt "..." --setup-script ./setup.sh --skill ./skills/my-skill --output-dir ./runs/demo`

### `bin/run_skill.py`

Alternative local execution path (no Docker). Runs the full pipeline in one process:
1. Invoke `pi` with extension, model, skill, prompt
2. Detect session file, copy to output dir
3. Enrich → extract → summarize → write bundle

Used by `explore.py --local`. Useful for development but doesn't provide the isolation Docker gives.

CLI: `python bin/run_skill.py --prompt "..." --output-dir ./runs/demo --model closeai/glm-5`

### `extensions/env-snapshot.ts`

`pi` extension that captures environment state before and after mutating tool calls. Baked into the Docker image.

Listens for:
- **`tool_call` event:** snapshots filesystem (file SHA-256 hashes up to 4 levels deep), git state (HEAD, branch, status, diff, cached diff), and optionally package manager state (pip freeze, node version)
- **`tool_result` event:** snapshots again and writes `diff-{toolCallId}.json` with lists of added/removed/modified files, git change flag, env change flag

Tracks tool calls to: `write`, `edit`, `bash` (when the command matches file-mutating patterns like `touch`, `rm`, `mv`, `cp`, `mkdir`, `sed`, `git`, `>`), and package install commands (`pip install`, `npm install`, etc.).

Output location controlled by `SUMMARY_PROBE_TRACE_DIR` environment variable (defaults to `~/.summary-probe/traces`).

## Phase 2: Analysis

All analysis runs on the host, after the container exits.

### `bin/enrich_session.py`

Inserts environment diffs back into the session stream.

1. Load `diff-*.json` files from the diff directory, indexed by `toolCallId`
2. After each `toolResult` message that has a matching diff, insert a `state_diff` entry
3. Rewire the parentId chain: any assistant message whose parent was a toolResult with a diff now points to the `state_diff` instead (follows the toolCallId chain, not just positional adjacency)

This makes environment deltas part of the step extraction context.

### `bin/extract_run_steps.py`

Converts an enriched session JSONL into canonical local step objects `u_t`.

For each `toolResult` in the session:
1. Find the parent assistant message (contains thinking + toolCall blocks)
2. Find the preceding user message (if any)
3. Find the state_diff (if any, by following parentId → state_diff entries)
4. Find the follow-up assistant message (if any, linked via parentId to the state_diff or toolResult)
5. Assemble into a step with: `userText`, `thoughtBefore`, `action`, `observation`, `effects`, `thoughtAfter`, `finalText`

Output: `raw.enriched.steps.json` — a JSON array of step objects.

### `bin/summarize_prefixes.py`

For every prefix `u_1..u_t`, produces a structured summary record.

Each record contains:
- `depth`: the prefix length (1-indexed)
- `stepId`: the tool call ID of the last step
- `summary`: structured JSON with 6 fields (objective, conclusion, evidence, next_action, prompt_environment_dependencies, raw_summary)
- `local_context`: trace context of the last step (action, observation, effects, thoughtBefore, thoughtAfter, userText)

Output: `summaries.json` — a JSON array of records, one per depth.

### `bin/summary_tree.py`

Maintains the summary tree. Two CLI commands:

- `insert` — insert a run's summaries, creating or merging nodes depth-by-depth
- `print` — display the tree structure with visit counts and conclusions

Equivalence checking (`summaries_equivalent`):
- With LLM: sends both `(summary, local_context)` pairs, gets `{equivalent, confidence, explanation}`
- Without LLM: weighted heuristic over summary fields (50%), tool/error context (30%), and env effect counts (20%), threshold ≥ 0.65

### `bin/verify_execution.py`

Runs final correctness checks on a run's produced artifact.

1. Execute shell commands from a checks file in the exported workspace
2. Produce a heuristic verdict (pass if all checks pass, fail if any fail)
3. Optionally ask the LLM for a judgment
4. Write `verification.json` and update the run bundle metadata

## Phase 3: Exploration

### `bin/select_frontier.py`

Scores and ranks tree nodes for exploration priority.

Scoring criteria:
- Failure rate (×3 weight)
- Underexploration: many visits but few children (up to +2)
- Leaf node bonus (+1.5)
- Low visit count bonus (+1)
- Narrow trigger: only 1–2 runs (+0.5)
- Depth penalty (−0.1 per level)

CLI: `python bin/select_frontier.py --tree summary_tree.json --top-k 5`

### `bin/propose_divergent_test.py`

Given a `summaries.json` and a target depth `k`:
1. Preserve the prefix: summaries at depths 1..k-1
2. Propose an alternative summary at depth k (LLM or heuristic inversion)
3. Generate a candidate `{prompt, env_description}` that should preserve the prefix and flip the target

Output: `divergent_test_proposal.json`

CLI: `python bin/propose_divergent_test.py --summaries summaries.json --target-depth 3`

### `bin/generate_setup_script.py`

Converts a `(prompt, env_description)` pair into a concrete bash setup script for Docker.

- With LLM: generates a full script that creates directory structures, installs dependencies, sets up git state, writes config files
- Without LLM: produces a minimal `git init` stub with comments
- Can optionally modify a base setup script (via `--base-setup`)

CLI: `python bin/generate_setup_script.py --prompt "..." --env-description "..." --out setup.sh`

### `bin/validate_branch.py`

Checks whether a new run achieved the intended exploration goal:

1. **Prefix preservation:** compare summaries at depths 1..k-1 (LLM semantic comparison or structural similarity with 0.6 threshold)
2. **Target divergence:** check whether the summary at depth k changed (LLM judgment or similarity scoring)
3. **Valid branch test:** both conditions met

CLI: `python bin/validate_branch.py --original-summaries orig.json --new-summaries new.json --target-depth 3`

### `bin/explore.py`

The orchestrator that runs the full iterative exploration loop.

Each iteration:
1. `select_frontier` → pick a node from the tree
2. `propose_divergent_test` → hypothesize alternative summary + test case
3. `generate_setup_script` → create Docker setup script from env_description
4. `docker_execute` → start container, run agent, copy back results, analyze locally
5. `validate_branch` → check prefix preservation + target divergence
6. `insert_run` → update the summary tree with new run
7. `verify_execution` → run final artifact checks

Stops when `max_iterations` is reached or no frontier nodes remain.

Output per iteration: `divergent_test_proposal.json`, `setup.sh`, `validation.json`, `iteration_result.json`, and a complete `run/` directory.

Aggregate output: `exploration_summary.json` with total iterations, completed count, valid branch count, and tree size.

CLI:
```bash
python bin/explore.py \
  --tree summary_tree.json \
  --base-summaries runs/demo/summaries.json \
  --output-dir exploration/ \
  --max-iterations 10 \
  --base-setup setup.sh \
  --skill skills/my-skill
```

Flags:
- `--local` — run pi on host instead of Docker
- `--no-llm` — use heuristic fallbacks for all LLM calls
- `--image` — Docker image name (default: `summary-probe:latest`)
- `--model` — model for pi (default: `closeai/glm-5`)

## Recommended reading order

1. `README.md` — project overview and quick start
2. `METHOD.md` — technical method with data flow diagrams
3. `COMPONENTS.md` — this file
4. `PI_AGENT_NOTES.md` — how pi sessions are structured
5. `proposal.md` — the research proposal
