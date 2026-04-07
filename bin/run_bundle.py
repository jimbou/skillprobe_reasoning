from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional


def stable_hash(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def ensure_parent(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def write_json(path: str | Path, data: Dict[str, Any]) -> None:
    p = ensure_parent(path)
    with open(p, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)


def read_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


@dataclass
class RunBundle:
    run_id: str
    run_dir: str
    prompt: str
    mode: str
    model: Optional[str]
    skill_path: Optional[str]
    skill_cmd: Optional[str]
    session_file: Optional[str]
    diff_dir: Optional[str]
    artifacts: Dict[str, str] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def save(self, path: str | Path) -> None:
        write_json(path, self.to_dict())

    @staticmethod
    def load(path: str | Path) -> "RunBundle":
        data = read_json(path)
        return RunBundle(
            run_id=data["run_id"],
            run_dir=data["run_dir"],
            prompt=data["prompt"],
            mode=data["mode"],
            model=data.get("model"),
            skill_path=data.get("skill_path"),
            skill_cmd=data.get("skill_cmd"),
            session_file=data.get("session_file"),
            diff_dir=data.get("diff_dir"),
            artifacts=data.get("artifacts", {}),
            metadata=data.get("metadata", {}),
        )
