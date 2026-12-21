# ARD 1.0 schema check

Checks that what the hub serves in ARD formats ([`../ard.md`](../ard.md)) matches the schemas
of ARD 1.0 (released 2026-12-17).

| File | What it is |
|---|---|
| `ard-1.0/` | The specification's schemas, unchanged, from ards-project/ard-spec at commit `26273d71` (2026-12-17): `ard-entry.schema.json` (JSON Schema, authoritative for entries and the well-known document), `ard.cddl` and `ai-catalog.cddl` (CDDL, validated together), `ard.openapi.yaml` (the registry API). |
| `samples/` | The well-known document, the nested capabilities catalogue, a `GET /agents` page, a search request and response, an explore request and response, and an error, from a hub built in a temporary folder by `make_samples.py`. |
| `make_samples.py` | Writes `samples/`. Run it from the `aimarket-hub` folder with the hub's virtualenv. |
| `checkable_grammar.py` | The CDDL rewritten into an equivalent form the CDDL tool can process (see below). |
| `check.sh` | Validates each sample against the CDDL, and checks that four broken copies are refused. |

```bash
.venv/bin/python docs/ard-conformance/make_samples.py
gem install --user-install cddl      # tested with cddl 0.12.14
docs/ard-conformance/check.sh
```

`tests/test_ard_conformance.py` runs the same checks on every test run: every entry the hub
serves (well-known document, nested catalogue, list items, search results without `score` and
`source`) against the JSON Schema's `ArdEntry`, both documents against `ArdManifest`, and every
response against the CDDL when the tool is installed.

## Why the CDDL is rewritten

`ard.cddl` unwraps AI Catalog's `CatalogEntry`, whose `(url: text // data: any)` group choice
makes cddl 0.12.14 stop with an internal error (`CDDL::Parser#grpent`) inside an unwrapped
group; `Subject` has a choice of the same kind. The specification's own test loads a patch to
the tool. This check rewrites the grammar instead: each choice becomes two map alternatives
(`CatalogEntryUrl` / `CatalogEntryData`, `SubjectDigest` / `SubjectUrl`) that are identical
but for the chosen members, and `ard-entry` and `search-result-item` unwrap each in turn.
`tdate` is read as `tstr`, as in the specification's test: JSON carries no CBOR tags. Every
rewrite asserts the text it replaces, so a change to the vendored files fails loudly.

The CDDL cannot refuse an entry carrying both `url` and `data`: `CatalogEntry`'s open
`* text => any` member takes the second one. The specification names the JSON Schema
authoritative for that rule, and the test checks it there.

## Licences

`ard.cddl`, `ard-entry.schema.json` and `ard.openapi.yaml` come from the ARD specification
repository, Apache License 2.0. `ai-catalog.cddl` is the AI Catalog specification's grammar as
that repository pins it, CC BY 4.0; its attribution header is kept.

The check of the earlier drafts (draft-bu-dawn-ard-discovery-00, hub 3.18.0 to 3.23.x) is in
the history of this folder.
