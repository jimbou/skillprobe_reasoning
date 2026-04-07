# SkillProbe

SkillProbe systematically tests coding agents by exploring their reasoning space. It executes a coding agent on controlled test cases, models each execution as a sequence of natural-language decision summaries, organizes executions into a tree of equivalence classes, and then generates new test cases designed to force the agent into unexplored reasoning branches.

The method is described in [`proposal.md`](proposal.md). The technical details are in [`METHOD.md`](METHOD.md).

## How it works in one paragraph

Run a coding agent (`pi`) on a `(prompt, environment)` pair inside Docker. Record everything the agent does: its reasoning, tool calls, tool outputs, and environment changes. Compress each prefix of that execution into a structured summary. Insert the summaries into a tree where each node is an equivalence class of "the agent made the same decision for the same reasons." Pick an interesting tree node (high failure rate, underexplored, etc.), hypothesize an alternative decision, generate a new `(prompt, environment)` that should preserve all earlier decisions but flip the one at the target node, execute again, and check whether the flip actually happened. Repeat.

## Layout

```
bin/
  llm_client.py              # OpenAI-compatible LLM wrapper
  prompts.py                 # all LLM prompt templates
  run_bundle.py              # RunBundle dataclass + JSON helpers
  run_skill.py               # execute one pi run locally, produce a run bundle
  enrich_session.py          # attach environment diffs to raw session
  extract_run_steps.py       # convert enriched session → canonical steps u_t
  summarize_prefixes.py      # convert steps → prefix summaries σ_t
  summary_tree.py            # summary tree: insert, equivalence, print
  select_frontier.py         # pick the next node to explore
  propose_divergent_test.py  # propose alternative summary + new test case
  generate_setup_script.py   # turn env_description into a Docker setup.sh
  validate_branch.py         # check: prefix preserved? target diverged?
  verify_execution.py        # run final checks on the produced artifact
  explore.py                 # the full iterative exploration loop
  container_entry.py         # runs inside the Docker container
  docker_execute.py          # host-side: start container, then analyze locally
extensions/
  env-snapshot.ts            # pi extension: snapshot env before/after tool calls
models.json                  # pi model configuration (baked into Docker image)
Dockerfile
requirements.txt
proposal.md                  # the research proposal
METHOD.md                    # technical method description
COMPONENTS.md                # what each module does
PI_AGENT_NOTES.md            # how pi sessions are structured
DOCKER_NEXT_STEPS.md         # remaining Docker work
```

## Quick start

### 1. Install

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 2. Set up LLM access (optional but recommended)

```bash
export CLOSE_API_KEY="sk-..."
```

The `CLOSE_API_KEY` is used in two places:
- Inside the Docker container: passed to `pi` for agent execution (via `models.json` which references `CLOSE_API_KEY`)
- On the host: used by the analysis scripts (`summarize_prefixes`, `summary_tree`, etc.) for LLM-backed summarization and equivalence

Without an API key, all LLM calls fall back to heuristics. The pipeline still runs but produces lower-quality summaries and equivalence judgments.

### 3. Build the Docker image

```bash
docker build -t summary-probe:latest .
```

The image includes:
- Node 20, Python 3, git, ripgrep, fd-find
- `pi` coding agent (installed globally via npm)
- `models.json` baked in at `/home/agent/.pi/agent/models.json`
- `env-snapshot.ts` extension baked in at `/home/agent/.summary-probe/extensions/`
- The `bin/` scripts at `/home/agent/.summary-probe/bin/`

### 4. Run one test case

```bash
.venv/bin/python bin/docker_execute.py \
  --prompt "inspect this repo and fix the failing tests" \
  --setup-script ./setup.sh \
  --skill ./skills/my-skill \
  --output-dir ./runs/demo
```

What happens:

1. **Docker container starts** with `--rm --network=host`
2. **Inside container:** creates a temp workdir, runs `setup.sh` to prepare the environment, runs `pi --skill /input/skill -e env-snapshot.ts -p "prompt"`, copies session + workspace + diffs to `/output`
3. **Container exits** and is auto-removed
4. **On the host:** `docker_execute.py` runs the analysis pipeline locally:
   - `enrich_session` → attach environment diffs
   - `extract_steps` → canonical local steps
   - `summarize_prefixes` → prefix summaries
   - writes `run.json` bundle

Output:

```
runs/demo/
  raw.jsonl                  # raw pi session (copied from container)
  raw.enriched.jsonl         # session + environment diffs (produced locally)
  raw.enriched.steps.json    # canonical local steps u_t (produced locally)
  summaries.json             # prefix summaries σ_t (produced locally)
  run.json                   # run bundle metadata
  diffs/                     # per-tool-call environment snapshots (from extension)
  workspace/                 # final state of the working directory
  sessions/                  # full pi sessions directory (backup)
  pi.stdout.txt              # pi stdout/stderr
  setup.stdout.txt           # setup script output
  setup.exit_code            # setup script exit code
  pi.exit_code               # pi exit code
  container_meta.json        # container execution metadata
```

### 5. Insert into the summary tree

```bash
.venv/bin/python bin/summary_tree.py insert \
  --tree ./summary_tree.json \
  --summaries ./runs/demo/summaries.json \
  --run-bundle ./runs/demo/run.json
```

### 6. Run the exploration loop

```bash
.venv/bin/python bin/explore.py \
  --tree ./summary_tree.json \
  --base-summaries ./runs/demo/summaries.json \
  --output-dir ./exploration \
  --max-iterations 10 \
  --base-setup ./setup.sh \
  --skill ./skills/my-skill
```

Each iteration: select frontier → propose divergence → generate setup script → start Docker container → execute agent → copy back results → analyze locally → validate → update tree.

Output:

```
exploration/
  iter_001/
    divergent_test_proposal.json   # proposed alternative + test case
    setup.sh                       # generated environment setup script
    target_summary.json            # the alternative summary to achieve
    validation.json                # prefix preserved? target diverged?
    iteration_result.json          # full iteration metadata
    run/                           # complete run bundle (same structure as step 4)
  iter_002/
    ...
  exploration_summary.json         # aggregate metrics across all iterations
```

### 7. Inspect the tree

```bash
.venv/bin/python bin/summary_tree.py print --tree ./summary_tree.json
```

## Docker execution model

The Docker container is a **disposable execution environment**. It runs the agent and nothing else:

```
Host                                    Container (--rm --network=host)
────                                    ──────────────────────────────
docker_execute.py                       container_entry.py
  │                                       │
  ├─ docker run                           ├─ mkdtemp → temp workdir
  │    -e CLOSE_API_KEY=...               ├─ bash setup.sh (in workdir)
  │    -v setup.sh:/input/setup.sh:ro     ├─ pi --skill /input/skill \
  │    -v skill:/input/skill:ro           │      -e env-snapshot.ts \
  │    -v output:/output                  │      -p "prompt"
  │                                       ├─ copy raw.jsonl → /output/
  │                                       ├─ copy sessions/ → /output/
  │                                       ├─ copy workspace/ → /output/
  │                                       ├─ diffs/ written to /output/ by extension
  │                                       └─ write container_meta.json
  │                                     container exits, auto-removed
  │
  ├─ enrich_session (local)             ← all analysis is local
  ├─ extract_steps (local)
  ├─ summarize_prefixes (local)
  └─ write run.json
```

Key points:
- `--network=host` avoids VPN/proxy issues
- `--rm` auto-removes the container when done
- The skill is mounted read-only at `/input/skill` and passed to pi via `--skill`
- `models.json` is baked into the image (no host mount needed)
- The extension (`env-snapshot.ts`) is baked into the image
- All analysis happens on the host after the container exits — the container only runs the agent

To test the container manually:

```bash
docker run --rm -it \
  -e CLOSE_API_KEY="$CLOSE_API_KEY" \
  -v "$PWD:/workspace" \
  summary-probe:latest
```

## Running without Docker

Add `--local` to `explore.py` to execute `pi` directly on the host instead of in a container. This uses `run_skill.py` which runs the full pipeline (execute + analyze) in one process. Useful for development but weakens reproducibility guarantees.

## Running without LLM

Add `--no-llm` to any script. All LLM-dependent steps fall back to heuristics:

- Summarization → extracts tool name and error/success status
- Equivalence → compares summary fields + tool name + error state + effect counts
- Divergence proposal → string-level inversion of the target summary
- Setup script generation → minimal git-init stub
- Validation → structural similarity scoring

The heuristics are functional but coarse. For research-quality results, use an LLM.
