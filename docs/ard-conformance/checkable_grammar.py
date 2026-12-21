"""ARD 1.0's CDDL in a form the reference Ruby tool (cddl 0.12.14) can process.

ard.cddl unwraps AI Catalog's ``CatalogEntry`` (ai-catalog.cddl), whose ``(url: text // data:
any)`` group choice crashes that tool inside an unwrapped group (``CDDL::Parser#grpent``), and
``Subject`` has a group choice of the same kind. The specification's own test loads a patch to
the tool for it; this check rewrites the grammar instead, into the equivalent form with two map
alternatives for each choice:

* ``CatalogEntry`` = ``CatalogEntryUrl`` / ``CatalogEntryData``, identical but for ``url`` or ``data``;
* ``Subject`` = ``SubjectDigest`` / ``SubjectUrl``;
* ``ard-entry`` and ``search-result-item`` unwrap each alternative in turn.

``tdate`` is read as ``tstr``, as the specification's test does: JSON carries no CBOR tags. Every
rewrite asserts the text it replaces, so a change to the vendored files fails here first.

    python3 checkable_grammar.py ard-1.0 > /tmp/ard-checkable.cddl
"""
from __future__ import annotations

import re
import sys
from pathlib import Path


def block(text: str, name: str) -> re.Match:
    m = re.search(r"^" + re.escape(name) + r" = \{\n.*?^\}\n", text, flags=re.S | re.M)
    assert m, name
    return m


def checkable(schemas: Path, start: str = "") -> str:
    ard = (schemas / "ard.cddl").read_text(encoding="utf-8")
    cat = re.sub(r"\btdate\b", "tstr", (schemas / "ai-catalog.cddl").read_text(encoding="utf-8"))

    m = block(cat, "CatalogEntry")
    b = m.group(0)
    assert "  (url: text // data: any),\n" in b
    url = b.replace("CatalogEntry = ", "CatalogEntryUrl = ").replace("  (url: text // data: any),\n", "  url: text,\n")
    data = b.replace("CatalogEntry = ", "CatalogEntryData = ").replace("  (url: text // data: any),\n", "  data: any,\n")
    cat = cat[:m.start()] + "CatalogEntry = CatalogEntryUrl / CatalogEntryData\n\n" + url + "\n" + data + cat[m.end():]
    m = block(cat, "Subject")
    b = m.group(0)
    assert "  (digest: text, ? url: text // url: text),\n" in b
    d = b.replace("Subject = ", "SubjectDigest = ").replace("  (digest: text, ? url: text // url: text),\n", "  digest: text,\n  ? url: text,\n")
    u = b.replace("Subject = ", "SubjectUrl = ").replace("  (digest: text, ? url: text // url: text),\n", "  url: text,\n")
    cat = cat[:m.start()] + "Subject = SubjectDigest / SubjectUrl\n\n" + d + "\n" + u + cat[m.end():]
    old = "ard-entry = {\n  ard-entry-local,\n  ~CatalogEntry\n}\n"
    assert old in ard
    ard = ard.replace(old, "ard-entry = {\n  ard-entry-local,\n  ~CatalogEntryUrl\n} / {\n  ard-entry-local,\n  ~CatalogEntryData\n}\n")
    m = block(ard, "search-result-item")
    b = m.group(0)
    assert "  ~ard-entry\n" in b
    url_alt, data_alt = (b.replace("search-result-item = ", "").replace(
        "  ~ard-entry\n", f"  ard-entry-local,\n  ~CatalogEntry{v}\n") for v in ("Url", "Data"))
    ard = ard[:m.start()] + "search-result-item = " + url_alt.rstrip("\n") + " / " + data_alt + ard[m.end():]
    if start:
        ard = re.sub(r"^start = .*$", f"start = {start}", ard, count=1, flags=re.M)
    return ard + "\n" + cat


if __name__ == "__main__":
    sys.stdout.write(checkable(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else ""))
