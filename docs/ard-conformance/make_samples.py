"""Write samples/: what a hub serves in ARD 1.0 formats, from a hub built in a temporary folder.

Run from the aimarket-hub folder: ``.venv/bin/python docs/ard-conformance/make_samples.py``.
The hub is the one tests/test_ard_conformance.py builds (three capabilities, https://hub.example.com,
a fresh signing key), so the signatures in the samples are real but the key is thrown away.
"""
from __future__ import annotations

import importlib.util
import json
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("conformance", HERE.parents[1] / "tests" / "test_ard_conformance.py")
conformance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(conformance)

with tempfile.TemporaryDirectory() as tmp:
    client, db = conformance.build_hub(Path(tmp))
    try:
        with client:
            served = conformance.responses(client)
    finally:
        db.close()
(HERE / "samples").mkdir(exist_ok=True)
for name, document in served.items():
    (HERE / "samples" / f"{name}.json").write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n",
                                                  encoding="utf-8")
    print("wrote", f"samples/{name}.json")
