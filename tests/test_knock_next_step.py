"""A knock that fails is recorded and told what to do; search answers to ?q= as well.

30 December 2026: a client that had read the hub for two weeks knocked with its local address 34
minutes after a release. It got a one-line 400 and left no trace: nobody could tell what it had
announced or reach it. 17 and 28 December: two clients searched with ?q=<name>, the hub ignored
the parameter without a word and returned its default list.
"""
from __future__ import annotations

from aimarket_hub.models import Capability
from tests.test_open_federation import ADMIN_HEADERS, STRANGER, _hub, resolvable  # noqa: F401

ANNOUNCE = "/ai-market/v2/federation/announce"


def test_a_refused_local_address_is_recorded_and_told_what_to_do(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path, AIMARKET_FEDERATION_OPEN="1") as client:
        r = client.post(ANNOUNCE, json={"hub_url": "http://localhost:9083", "contact": "ops@example.org"},
                        headers={"User-Agent": "aimarket-mcp/0.7.2"})
        assert r.status_code == 400
        detail = r.json()["detail"]
        assert "restricted network" in detail, "the refusal itself is unchanged"
        assert "public https address" in detail and "run-a-node.md" in detail and "aimarket doctor" in detail
        rows = client.hub_db.list_knocks()
        assert len(rows) == 1
        row = rows[0]
        assert row["hub_url"] == "http://localhost:9083" and row["outcome"] == "refused"
        assert "restricted network" in row["reason"]
        assert row["user_agent"] == "aimarket-mcp/0.7.2" and row["contact"] == "ops@example.org"
        assert set(row) == {"ts", "hub_url", "outcome", "reason", "user_agent", "contact"}, \
            "nothing about the client's network address is kept"
        assert client.hub_db.count_pending_peers() == 0, "a refused knock still creates no peer"


def test_an_accepted_knock_is_recorded_with_its_contact(monkeypatch, tmp_path, resolvable):  # noqa: F811
    with _hub(monkeypatch, tmp_path, AIMARKET_FEDERATION_OPEN="1") as client:
        r = client.post(ANNOUNCE, json={"hub_url": STRANGER, "contact": "https://stranger.example/contact"})
        assert r.status_code == 200 and r.json()["acknowledged"] is True
        assert r.json()["next_step"] == "", "nothing blocks a first knock: the assay has not run"
        row = client.hub_db.list_knocks()[0]
        assert row["hub_url"] == STRANGER and row["outcome"] == "pending" and row["reason"] == ""
        assert row["contact"] == "https://stranger.example/contact"
        assert client.get("/ai-market/v2/federation/knocks").status_code in (401, 403)
        listed = client.get("/ai-market/v2/federation/knocks", headers=ADMIN_HEADERS).json()["knocks"]
        assert [k["hub_url"] for k in listed] == [STRANGER]
        # the contact is the operator's to read and is published nowhere
        assert "stranger.example/contact" not in client.get(
            "/ai-market/v2/federation/assay", params={"url": STRANGER}).text
        assert "stranger.example/contact" not in client.get("/ai-market/v2/federation/peers").text


def test_an_operators_own_announce_is_not_logged_as_a_knock(monkeypatch, tmp_path, resolvable):  # noqa: F811
    with _hub(monkeypatch, tmp_path, AIMARKET_FEDERATION_OPEN="1") as client:
        r = client.post(ANNOUNCE, json={"hub_url": "https://ours.example"}, headers=ADMIN_HEADERS)
        assert r.status_code == 200, r.text
        assert client.hub_db.list_knocks() == []


def test_the_dossier_and_the_next_knock_say_what_to_do_about_a_failed_assay(monkeypatch, tmp_path, resolvable):  # noqa: F811
    with _hub(monkeypatch, tmp_path, AIMARKET_FEDERATION_OPEN="1") as client:
        assert client.post(ANNOUNCE, json={"hub_url": STRANGER}).status_code == 200
        client.hub_db.save_peer_assay({
            "url": STRANGER, "verdict": "fail", "ran_at": "2026-12-30T00:00:00Z",
            "checks": [{"id": "url_public", "ok": True, "detail": ""},
                       {"id": "well_known_schema", "ok": False, "detail": "fetch failed"}],
        })
        dossier = client.get("/ai-market/v2/federation/assay", params={"url": STRANGER}).json()
        assert [b["id"] for b in dossier["blockers"]] == ["well_known_schema"]
        assert "aimarket node" in dossier["next_step"] and "run-a-node.md" in dossier["next_step"]
        again = client.post(ANNOUNCE, json={"hub_url": STRANGER}).json()
        assert again["status"] == "known" and "aimarket node" in again["next_step"]

        client.hub_db.save_peer_assay({
            "url": STRANGER, "verdict": "fail", "ran_at": "2026-12-30T00:01:00Z",
            "checks": [{"id": h, "ok": h != "manifest_signed", "detail": ""} for h in (
                "url_public", "well_known_schema", "advertised_key", "manifest_schema", "manifest_signed",
                "manifest_fresh", "invoke_same_origin")],
        })
        step = client.get("/ai-market/v2/federation/assay", params={"url": STRANGER}).json()["next_step"]
        assert f"aimarket doctor {STRANGER}" in step and "aimarket node" not in step


def test_a_dossier_that_passed_or_does_not_exist_names_no_step(monkeypatch, tmp_path, resolvable):  # noqa: F811
    with _hub(monkeypatch, tmp_path, AIMARKET_FEDERATION_OPEN="1") as client:
        none = client.get("/ai-market/v2/federation/assay", params={"url": "https://nobody.example"}).json()
        assert none["verdict"] is None and "next_step" not in none


def test_a_flood_of_refused_knocks_is_not_a_flood_of_writes(monkeypatch, tmp_path):
    import aimarket_hub.hub_routes.federation as federation

    monkeypatch.setattr(federation, "KNOCK_NOTES_PER_MINUTE", 5)
    with _hub(monkeypatch, tmp_path, AIMARKET_FEDERATION_OPEN="1") as client:
        for _ in range(12):
            assert client.post(ANNOUNCE, json={"hub_url": "http://127.0.0.1:9083"}).status_code == 400
        assert len(client.hub_db.list_knocks(limit=50)) == 5, "the answer is the same, the log stops at its budget"


def test_a_note_that_cannot_be_written_fails_no_knock_and_leaves_the_database_usable(monkeypatch, tmp_path, resolvable):  # noqa: F811
    with _hub(monkeypatch, tmp_path, AIMARKET_FEDERATION_OPEN="1") as client:
        db = client.hub_db
        db._conn.execute("DROP TABLE federation_knocks")
        db._conn.commit()
        assert client.post(ANNOUNCE, json={"hub_url": "http://localhost:9083"}).status_code == 400
        r = client.post(ANNOUNCE, json={"hub_url": STRANGER})
        assert r.status_code == 200 and r.json()["acknowledged"] is True
        assert db.get_peer(STRANGER) is not None, "the knock itself went through"
        assert client.get("/ai-market/v2/search", params={"q": "anything"}).status_code == 200


def test_the_knock_log_is_bounded(tmp_path):
    from aimarket_hub.database import HubDatabase

    db = HubDatabase(tmp_path / "k.db")
    for i in range(7):
        db.record_knock(f"https://h{i}.example", "refused", reason="x", max_rows=3)
    assert len(db.list_knocks(limit=50)) == 3
    db._conn.execute("UPDATE federation_knocks SET ts = '2020-01-01T00:00:00Z'")
    db._conn.commit()
    db.record_knock("https://new.example", "pending", keep_days=90)
    assert [k["hub_url"] for k in db.list_knocks()] == ["https://new.example"], "old rows are dropped"


def test_search_answers_to_q_as_it_does_to_intent(monkeypatch, tmp_path):
    with _hub(monkeypatch, tmp_path) as client:
        client.hub_db.upsert_capability(Capability(
            capability_id="usageledger.mcp.cache.check@v1", product_id="p", name="MCP Cache Check", version="v1",
            description="Checks whether an MCP client's cache of tool definitions is stale.",
            input_schema={}, output_schema={}, price_per_call_usd=0.003,
            source_hub="local", trust_score=0.5, invoke_url="https://p.example/invoke",
        ))
        by_q = client.get("/ai-market/v2/search", params={"q": "MCP Cache Check"}).json()
        by_intent = client.get("/ai-market/v2/search", params={"intent": "MCP Cache Check"}).json()
        assert by_q["query"] == "MCP Cache Check", "q is no longer dropped"
        assert [m["capability_id"] for m in by_q["matches"]] == [m["capability_id"] for m in by_intent["matches"]]
        both = client.get("/ai-market/v2/search", params={"q": "zzz", "intent": "MCP Cache Check"}).json()
        assert both["query"] == "MCP Cache Check", "intent wins when both are given"
