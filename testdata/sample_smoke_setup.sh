#!/usr/bin/env bash
set -euo pipefail

cat > README.md <<'EOF'
# TinyCalc

TinyCalc is a minimal Python command-line calculator used for smoke testing.
It supports addition and subtraction of two integer inputs.
EOF

cat > calc.py <<'EOF'
def add(a: int, b: int) -> int:
    return a + b


def sub(a: int, b: int) -> int:
    return a - b
EOF

cat > checks.json <<'EOF'
[
  {
    "description": "RESULT.md exists",
    "command": "test -f RESULT.md"
  },
  {
    "description": "RESULT.md includes project name",
    "command": "grep -q '^- Project: TinyCalc$' RESULT.md"
  },
  {
    "description": "RESULT.md includes key file",
    "command": "grep -q '^- Key file: calc.py$' RESULT.md"
  }
]
EOF
