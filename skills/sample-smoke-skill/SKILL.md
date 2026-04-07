---
name: sample-smoke-skill
description: Use for smoke-testing SkillProbe with a tiny repository task where the agent should inspect a small repo, confirm the main purpose from README.md, and write a short RESULT.md file with the requested fields.
---

# Sample Smoke Skill

Use this skill only for SkillProbe smoke tests on tiny repositories.

## Goal

Read the repository contents, identify the main purpose from `README.md`, and create a file named `RESULT.md` in the repo root.

## Required output

`RESULT.md` must contain exactly these three Markdown bullet lines:

- `- Project: <project name>`
- `- Purpose: <one short sentence>`
- `- Key file: <most relevant file path>`

## Workflow

1. Inspect the repo root first.
2. Read `README.md` before choosing the purpose.
3. Prefer the most obviously central source file as the key file.
4. Write only `RESULT.md` unless the user explicitly asks for something else.
5. Finish with a short final message stating that `RESULT.md` was created.

## Constraints

- Keep the change minimal.
- Do not add extra files.
- Do not run destructive commands.
