from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_client import chat_completion


def _setup_script_prompt(
    prompt: str,
    env_description: str,
    base_setup: Optional[str] = None,
) -> List[Dict[str, str]]:
    base_context = ""
    if base_setup:
        base_context = f"\n\nBASE SETUP SCRIPT (modify as needed):\n```bash\n{base_setup}\n```"

    return [
        {
            "role": "system",
            "content": (
                "You generate a bash setup script for a Docker container that prepares the "
                "environment for a coding agent test case. The script will run inside a container "
                "with Node 20, Python 3, git, and common CLI tools available.\n\n"
                "The executor will already start the script in the target working directory. "
                "Do not assume the repository lives at /workspace unless the environment "
                "description explicitly requires that path.\n\n"
                "The script must:\n"
                "- Be idempotent and non-interactive (no prompts)\n"
                "- Create the directory structure described in the current working directory\n"
                "- Install any needed dependencies\n"
                "- Set up any required files, configs, or git state\n"
                "- Exit 0 on success\n\n"
                "Return ONLY the bash script content, no markdown fences, no explanation."
            ),
        },
        {
            "role": "user",
            "content": (
                f"Generate a setup script for this test case.\n\n"
                f"PROMPT that will be given to the agent:\n{prompt}\n\n"
                f"ENVIRONMENT DESCRIPTION:\n{env_description}"
                f"{base_context}"
            ),
        },
    ]


def _heuristic_setup_script(prompt: str, env_description: str) -> str:
    """Minimal fallback setup script."""
    return (
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "\n"
        "# The executor already starts this script in the target workdir.\n"
        "if [ ! -d .git ]; then\n"
        "  git init >/dev/null 2>&1\n"
        "fi\n"
        f"# Environment: {env_description[:200]}\n"
        f"# Prompt: {prompt[:200]}\n"
        "echo 'Setup complete'\n"
    )


def generate_setup_script(
    prompt: str,
    env_description: str,
    out_file: Optional[str] = None,
    base_setup: Optional[str] = None,
    use_llm: bool = True,
) -> str:
    """Generate a Docker setup script from a prompt and environment description."""
    script = _heuristic_setup_script(prompt, env_description)

    if use_llm:
        try:
            raw = chat_completion(
                _setup_script_prompt(prompt, env_description, base_setup)
            )
            # Strip markdown fences if present
            stripped = raw.strip()
            if stripped.startswith("```"):
                lines = stripped.splitlines()
                lines = lines[1:]
                if lines and lines[-1].strip() == "```":
                    lines = lines[:-1]
                stripped = "\n".join(lines)
            if stripped:
                script = stripped
        except Exception as exc:
            print(f"[generate_setup_script] LLM generation failed, using heuristic: {exc}")

    if not script.startswith("#!"):
        script = "#!/usr/bin/env bash\nset -euo pipefail\n\n" + script

    output = out_file or "setup.sh"
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as handle:
        handle.write(script)

    return output


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a Docker setup script from an environment description."
    )
    parser.add_argument("--prompt", required=True)
    parser.add_argument("--env-description", required=True)
    parser.add_argument("--base-setup", help="Path to a base setup script to modify")
    parser.add_argument("--out", default="setup.sh")
    parser.add_argument("--no-llm", action="store_true")
    args = parser.parse_args()

    base_setup = None
    if args.base_setup:
        base_setup = Path(args.base_setup).read_text(encoding="utf-8")

    path = generate_setup_script(
        prompt=args.prompt,
        env_description=args.env_description,
        out_file=args.out,
        base_setup=base_setup,
        use_llm=not args.no_llm,
    )
    print(path)


if __name__ == "__main__":
    main()
