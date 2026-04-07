# Pi Agent Notes

This file explains how the `pi` coding agent is used in this project and what assumptions the pipeline makes about its output.

## 1. How this project uses `pi`

The project treats `pi` as the execution engine for a coding skill. It runs inside a Docker container with a controlled environment.

At a high level:
1. A setup script prepares the working directory (installs deps, creates files, initializes git)
2. `pi` is invoked with a prompt and a skill
3. `pi` reasons in a message stream, emitting tool calls and receiving observations
4. The env-snapshot extension records environment diffs around each mutating tool call
5. The session JSONL and diffs are copied out of the container to the host

The project does not need to understand every internal detail of `pi`. It only relies on the observable session structure.

## 2. How `pi` is invoked

Inside the Docker container, `container_entry.py` runs:

```bash
pi -e /home/agent/.summary-probe/extensions/env-snapshot.ts \
   --model closeai/glm-5 \
   --skill /input/skill \
   -p "the prompt text"
```

Key flags:
- `-e <path>` — load the env-snapshot extension
- `--model <provider/model>` — select the model (must exist in `models.json`)
- `--skill <path>` — load the skill directory (repeatable, additive)
- `-p` — print mode (non-interactive, single prompt)

The skill is mounted read-only at `/input/skill` inside the container.

## 3. Model configuration

`models.json` is baked into the Docker image at `/home/agent/.pi/agent/models.json`. It defines:

- **closeai** provider (`api.openai-proxy.org`): `deepseek-reasoner`, `gemini-2.5-pro`, `o4-mini`, `glm-5`, `qwen3.5-plus`
- **302ai** provider (`api.302.ai`): `deepseek-chat`

API keys are referenced by environment variable name. The `CLOSE_API_KEY` env var is passed into the container via `docker run -e`.

The default model is `closeai/glm-5`. Override with `--model` on `docker_execute.py` or `explore.py`.

## 4. Session structure assumptions

The normalization code assumes a session JSONL contains events such as:

- `session` — session start, contains `cwd`
- `model_change` — model selection, contains `provider` and `modelId`
- `thinking_level_change` — thinking level update
- `message` — a message event with a `role`

Message roles:
- `user` — user prompt
- `assistant` — agent response, may contain content blocks: `thinking`, `text`, `toolCall`
- `toolResult` — tool output, contains `toolCallId`, `toolName`, `isError`, and content

## 5. The local step pattern the code expects

The normalization logic is built around this pattern:

```
assistant(thinking + toolCall)
  → toolResult
  → optional state_diff (inserted by enrich_session)
  → optional assistant followup
```

That becomes one local step `u_t`. The code does not assume a global symbolic state — it only extracts observable local decisions.

## 6. Why the extension exists

`pi` itself provides reasoning text, tool calls, and tool outputs. But the method also needs environment deltas after each step.

The extension (`extensions/env-snapshot.ts`):
- Listens to `tool_call` and `tool_result` events
- Snapshots filesystem (file hashes), git state, and package manager state
- Writes `diff-{toolCallId}.json` files to `$SUMMARY_PROBE_TRACE_DIR`

The enrichment step (`enrich_session.py`) inserts those diffs back into the session stream so that `extract_run_steps.py` can include them in each `u_t`.

## 7. Docker execution model

```
Host                                   Container
────                                   ─────────
docker_execute.py                      container_entry.py
  │                                      │
  ├─ docker run --rm --network=host      ├─ mkdtemp
  │    -e CLOSE_API_KEY=...              ├─ bash setup.sh
  │    -v setup.sh:/input/setup.sh:ro    ├─ pi --skill /input/skill -e ext -p prompt
  │    -v skill:/input/skill:ro          ├─ copy raw.jsonl → /output/
  │    -v output:/output                 ├─ copy workspace/ → /output/
  │                                      ├─ diffs/ already in /output/ (extension)
  │                                      └─ write container_meta.json
  │                                    container exits
  │
  ├─ enrich_session (local)
  ├─ extract_steps (local)
  ├─ summarize_prefixes (local)
  └─ write run.json

```

Key points:
- `--network=host` avoids VPN/proxy issues
- `--rm` auto-removes the container
- `models.json` and extensions are baked into the image (no mount needed)
- All analysis runs on the host after the container exits
- The container is disposable — one per test case

## 8. What the pipeline needs from `pi`

The method only needs:
- Reasoning fragments (thinking blocks)
- Tool actions (toolCall blocks)
- Observations (toolResult messages)
- Environment diffs (from the extension)
- Final outcome (exit code, final text)

`pi` provides the first three. The extension provides the fourth. That is enough to build:
- Local steps `u_t`
- Prefix summaries `σ_t`
- Summary tree insertions

No hand-designed runtime abstraction inside the agent is needed.

## 9. Practical caveats

### 9.1 Session structure may drift across `pi` versions

If `pi` changes event types, message role names, or content block formats, then `extract_run_steps.py` and `enrich_session.py` may need updates. The current image uses `@mariozechner/pi-coding-agent@0.62.0`.

### 9.2 The extension only sees what the agent exposes through tool events

If `pi` changes how tool events are emitted, the environment-diff capture may break or become incomplete.

### 9.3 Model availability depends on API key

The `CLOSE_API_KEY` must be valid for the provider referenced in `models.json`. If it expires or the provider is unreachable, `pi` will fail inside the container.
