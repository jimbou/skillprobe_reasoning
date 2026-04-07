# Docker Next Steps

This file explains what still needs to be done to make the Docker path robust.

The current `new_method/` folder already has:

- a Docker image
- a host-side wrapper: [`bin/docker_execute.py`](/home/jim/.pi/agent/new_method/bin/docker_execute.py)
- a container-side entrypoint: [`bin/container_entry.py`](/home/jim/.pi/agent/new_method/bin/container_entry.py)

That is enough for a scaffold, but not yet enough for a production-quality execution path.

## 1. Immediate gaps

### 1.1 Agent config is not mounted yet

The current Docker wrapper mounts:

- the repo itself
- the setup script
- the output dir
- optionally the skill

It does not yet mount the `pi` config files usually needed by the agent:

- `models.json`
- `auth.json`
- `settings.json`

Without those, real `pi` runs may fail unless the container already has equivalent config.

### 1.2 Session path assumptions need validation

`run_skill.py` currently assumes the session JSONL will appear under:

```text
~/.pi/agent/sessions
```

That matches the prior repo’s expectations, but it should be validated once with a real run in this new image.

### 1.3 Workspace export is still simple file copying

`container_entry.py` currently copies the workspace tree into:

```text
output/workspace/
```

This is good enough to start, but later you probably want:

- tarball export
- file manifest with hashes
- optional git diff export

### 1.4 No canonical setup-script schema yet

The Docker flow can run a setup script, but the project still needs a disciplined way to generate those scripts from environment descriptions.

That belongs in the next iteration of the test-generation path.

## 2. Recommended next implementation order

### Step 1: make container auth/config explicit

Update [`bin/docker_execute.py`](/home/jim/.pi/agent/new_method/bin/docker_execute.py) to mount:

- host `models.json`
- host `auth.json`
- host `settings.json`

Prefer explicit CLI args, for example:

```text
--models-json
--auth-json
--settings-json
```

and only fall back to default host paths if omitted.

Why:

- it makes the executor portable
- it avoids hidden host assumptions
- it makes the copied folder easier to run elsewhere

### Step 2: validate one full real `pi` run in Docker

Do a real end-to-end smoke test:

1. build image
2. run a trivial setup script
3. run a trivial prompt
4. confirm output bundle contains:
- `raw.jsonl`
- `raw.enriched.jsonl`
- `raw.enriched.steps.json`
- `summaries.json`
- `run.json`

This is the first real milestone for the new folder.

### Step 3: add canonical container metadata to `run.json`

The run bundle should later record:

- docker image name
- image digest if available
- container name
- setup script path / hash
- workspace export path
- execution start / end time

Right now only the basic bundle exists.

### Step 4: separate host executor from container contract

Right now the host wrapper knows too much about the container layout.

The cleaner contract is:

- host wrapper mounts inputs
- host wrapper calls one stable container entrypoint
- container entrypoint owns all in-container paths and pipeline steps

That means:

- fewer path assumptions in the host wrapper
- easier image evolution later

### Step 5: make setup-script execution safer

The current setup path simply does:

```text
bash setup.sh
```

Later improvements should include:

- stricter error handling
- explicit working directory rules
- timeout control
- setup logs saved separately

Recommended artifacts to add:

- `setup.stdout.txt`
- `setup.exit_code`

### Step 6: add optional seeded workspace mounting

Some tests may want:

- empty workspace + setup script builds everything

and some may want:

- seed repo mounted read-only, then copied/mutated in setup

The wrapper already has a `--workspace-dir` placeholder, but this needs a clearer design.

Recommended policy:

- mount seeded workspace read-only
- setup script copies only what it needs into `/workspace`

That preserves reproducibility while supporting richer environments.

## 3. Suggested target Docker contract

The clean long-term contract is:

### Inputs mounted into container

- `/input/setup.sh`
- `/input/skill`
- `/input/models.json`
- `/input/auth.json`
- `/input/settings.json`
- optional `/input/seed-workspace`
- writable `/output`

### In-container working paths

- `/workspace` for actual execution
- `/home/agent/.summary-probe` for the tool code
- `/home/agent/.pi/agent` for `pi` runtime/session data

### Outputs written by container

- `/output/run.json`
- `/output/raw.jsonl`
- `/output/raw.enriched.jsonl`
- `/output/raw.enriched.steps.json`
- `/output/summaries.json`
- `/output/pi.stdout.txt`
- `/output/workspace/`
- `/output/verification.json` later

## 4. Why Docker matters for this method

The new method depends on preserving a reasoning prefix and forcing divergence at one chosen point.

That only makes sense if the environment is controlled.

Docker is not just execution convenience here. It is part of the method because it gives:

- reproducible environment setup
- attributable environment changes
- stable artifact export
- less host-state contamination

Without Docker-first execution, branch-validity claims become much weaker.

## 5. Short practical next step

If only one Docker improvement is done next, it should be:

1. add config mounts
2. run one real smoke test
3. confirm the output bundle is complete

That will tell you whether the new folder is already operational or still only structural.
