"""Mapping golden files (the diagram's "Mapping Golden File").

fixtures/mapping_samples.json holds raw vendor records per model type (scrubbed). The
golden file tests/golden/<Model>.json holds the exact canonical output they must map
to. Any mapping change that alters output fails the test until someone reviews the
diff and runs `acf golden <connector> --update`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _render(connector, samples: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    if connector.mapper is None:
        raise ValueError("connector has no mappings.yaml")
    return {model: connector.mapper.to_dicts(model, records) for model, records in samples.items()
            if not model.startswith("_")}


def check_golden(connector, folder: str | Path, update: bool = False) -> list[str]:
    """Returns a list of differences (empty = matches). With update=True, rewrites goldens."""
    folder = Path(folder)
    samples = json.loads((folder / "fixtures" / "mapping_samples.json").read_text(encoding="utf-8"))
    rendered = _render(connector, samples)
    golden_dir = folder / "tests" / "golden"
    diffs: list[str] = []
    for model, rows in rendered.items():
        path = golden_dir / f"{model}.json"
        text = json.dumps(rows, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        if update:
            golden_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            continue
        if not path.exists():
            diffs.append(f"{model}: no golden file (run acf golden --update and review it)")
            continue
        expected = json.loads(path.read_text(encoding="utf-8"))
        for i, (want, got) in enumerate(zip(expected, rows, strict=False)):
            for key in sorted(set(want) | set(got)):
                if want.get(key) != got.get(key):
                    diffs.append(f"{model}[{i}].{key}: golden={want.get(key)!r} now={got.get(key)!r}")
        if len(expected) != len(rows):
            diffs.append(f"{model}: golden has {len(expected)} rows, now {len(rows)}")
    return diffs
