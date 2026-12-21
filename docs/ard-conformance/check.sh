#!/usr/bin/env bash
# Validate samples/ against ARD 1.0's CDDL (ard-1.0/ard.cddl with ard-1.0/ai-catalog.cddl).
# Needs the CDDL tool: `gem install --user-install cddl` (tested with cddl 0.12.14). The tool
# cannot process the grammar as published, so the check uses the equivalent form
# checkable_grammar.py writes. Each sample must validate; each control (a broken copy) must not.
# tests/test_ard_conformance.py runs the same checks, and the JSON Schema check, on every test run.
set -uo pipefail
cd "$(dirname "$0")"
command -v cddl >/dev/null || { echo "cddl not found: gem install --user-install cddl" >&2; exit 2; }

fail=0
check() {  # check <rule> <json file> <expected: valid|invalid>
  local rules
  rules=$(mktemp)
  python3 checkable_grammar.py ard-1.0 "$1" > "$rules"
  if cddl "$rules" validate "$2" >/dev/null 2>&1; then got=valid; else got=invalid; fi
  rm -f "$rules"
  if [[ $got == "$3" ]]; then echo "ok    $1  $2  ($got)"; else echo "FAIL  $1  $2  (expected $3, got $got)"; fail=1; fi
}

check ard-manifest samples/well-known.json valid
check ard-manifest samples/capabilities.json valid
check list-response samples/agents.json valid
check search-request samples/search-request.json valid
check search-response samples/search-response.json valid
check explore-request samples/explore-request.json valid
check explore-response samples/explore-response.json valid
check error-response samples/error.json valid

controls=$(mktemp -d)
python3 - "$controls" <<'PY'
import json, sys
out = sys.argv[1]
a = json.load(open("samples/agents.json"))
del a["items"][0]["url"]
json.dump(a, open(f"{out}/agents-neither-url-nor-data.json", "w"))
m = json.load(open("samples/capabilities.json"))
m["entries"][0]["trustManifests"][0]["identity"] = "did:web:x"
json.dump(m, open(f"{out}/manifest-open-trust-manifest.json", "w"))
s = json.load(open("samples/search-response.json"))
s["results"][0]["score"] = 101
json.dump(s, open(f"{out}/search-score-101.json", "w"))
e = json.load(open("samples/error.json"))
e["status"] = 400
json.dump(e, open(f"{out}/error-extra-member.json", "w"))
PY
check list-response "$controls/agents-neither-url-nor-data.json" invalid
# An entry with both url and data passes the CDDL: CatalogEntry's open `* text => any` member
# takes the second one. ARD names the JSON Schema authoritative for that rule, and
# tests/test_ard_conformance.py checks it there.
check ard-manifest "$controls/manifest-open-trust-manifest.json" invalid
check search-response "$controls/search-score-101.json" invalid
check error-response "$controls/error-extra-member.json" invalid
rm -rf "$controls"
exit $fail
