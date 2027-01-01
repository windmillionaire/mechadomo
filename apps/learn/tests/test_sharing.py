"""Cross-user lesson & visual sharing tests (copy-on-open, symlink safety, revocation)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from conftest import make_settings
from fastapi.testclient import TestClient

from app.artifact_auth import LearnTokenSigner
from app.artifact_server import create_artifact_app
from app.db import Database
from app.main import create_learn_app


def test_cross_user_sharing_copy_on_open_trail_and_artifacts(tmp_path: Path) -> None:
    base_settings = make_settings(tmp_path)
    settings = replace(
        base_settings,
        member_emails=frozenset({"member@example.com", "kid2@example.com"}),
    )
    app = create_learn_app(settings)
    signer = LearnTokenSigner(settings.app_secret_key)
    db = Database(settings.db_path)

    owner_client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert owner_client.post("/api/auth/dev").status_code == 200
    owner_user = owner_client.get("/api/bootstrap").json()["user"]

    def _client_for(email: str, name: str) -> TestClient:
        u = db.upsert_user(email=email, name=name, role="member")
        c = TestClient(app, base_url="http://127.0.0.1:8190")
        c.cookies.set(signer.cookie_name, signer.sign({"uid": u["id"], "email": email}))
        return c

    # Owner creates a 2-lesson trail with an expansion, media file, and interactive visual
    root = owner_client.post(
        "/api/lessons",
        json={"topic": "Border Gateway Protocol", "domain_key": "tech"},
    ).json()["lesson"]
    child = owner_client.post(
        "/api/lessons",
        json={"topic": "CIDR and IP Subnetting", "domain_key": "math", "parent_lesson_id": root["id"]},
    ).json()["lesson"]
    first_sec = child["sections"][0]
    assert owner_client.post(
        f"/api/lessons/{child['id']}/sections/{first_sec['id']}/expand",
        json={},
    ).status_code == 200
    assert owner_client.patch(f"/api/lessons/{child['id']}", json={"status": "completed"}).status_code == 200

    # Place a media file + interactive visual in owner's child lesson workspace
    child_dir = settings.lesson_dir(owner_user["id"], child["id"])
    (child_dir / "media" / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    db.add_lesson_media(
        owner_user["id"],
        child["id"],
        source="generated",
        title="Subnet bit diagram",
        caption="32-bit prefix split",
        filename="diagram.png",
        mime_type="image/png",
    )
    art_dir = child_dir / "artifacts" / "cidr-explorer"
    art_dir.mkdir(parents=True, exist_ok=True)
    (art_dir / "meta.json").write_text(
        json.dumps({"title": "CIDR Explorer", "summary": "Interactive bit slicer"}),
        encoding="utf-8",
    )
    (art_dir / "index.html").write_text("<html><body><h1>CIDR Explorer</h1></body></html>", encoding="utf-8")

    # Recipients list includes allowlisted members even before first login
    recips = owner_client.get("/api/share/recipients").json()["recipients"]
    assert {r["email"] for r in recips} == {"member@example.com", "kid2@example.com"}

    # Create share targeted to member@example.com + visual + default include_trail=True
    share_res = owner_client.post(
        f"/api/lessons/{child['id']}/share",
        json={
            "recipient_emails": ["member@example.com"],
            "note": "Try tab 3!",
            "include_trail": True,
            "target_artifact_slug": "cidr-explorer",
        },
    )
    assert share_res.status_code == 200
    share = share_res.json()["share"]
    assert share["trail_count"] == 2
    assert share["target_artifact_slug"] == "cidr-explorer"
    assert share["target_artifact_title"] == "CIDR Explorer"
    assert f"#share={share['id']}" in share["share_url"]

    # Member sees it in inbox and opens (copy-on-open)
    kid1 = _client_for("member@example.com", "Kid One")
    inbox = kid1.get("/api/shares/inbox").json()["shares"]
    assert len(inbox) == 1
    assert inbox[0]["id"] == share["id"]
    assert inbox[0]["note"] == "Try tab 3!"

    opened = kid1.post(f"/api/shares/{share['id']}/open")
    assert opened.status_code == 200
    body = opened.json()
    assert body["reused"] is False
    assert body["is_owner"] is False
    assert body["target_artifact_slug"] == "cidr-explorer"
    cloned = body["lesson"]
    assert cloned["id"] != child["id"]
    assert cloned["title"] == "CIDR and IP Subnetting"
    assert cloned["status"] == "reading"  # Fresh personal progress, not owner's completed state
    assert cloned["shared_note"] == "Try tab 3!"
    assert cloned["shared_by_name"]
    assert len(cloned["breadcrumbs"]) == 1
    assert cloned["breadcrumbs"][0]["title"] == "Border Gateway Protocol"
    assert len(cloned["sections"][0]["expansions"]) == 1
    assert len(cloned["media"]) == 1
    assert len(cloned["artifacts"]) == 1 and cloned["artifacts"][0]["slug"] == "cidr-explorer"

    # Cloned interactive visual serves via isolated artifact server under kid1's own token
    art_client = TestClient(create_artifact_app(settings))
    art_resp = art_client.get(f"/learn/p/{cloned['artifact_token']}/artifacts/cidr-explorer/index.html")
    assert art_resp.status_code == 200
    assert "CIDR Explorer" in art_resp.text

    # Cloned media file serves under kid1's account
    med_resp = kid1.get(cloned["media"][0]["url"])
    assert med_resp.status_code == 200

    # Inbox cleared after opening, and re-opening same share reuses kid1's copy
    assert kid1.get("/api/shares/inbox").json()["shares"] == []
    reopened = kid1.post(f"/api/shares/{share['id']}/open").json()
    assert reopened["reused"] is True
    assert reopened["lesson"]["id"] == cloned["id"]

    # Targeted share restricts access to listed recipients; non-recipient kid2 is denied
    kid2 = _client_for("kid2@example.com", "Kid Two")
    assert kid2.post(f"/api/shares/{share['id']}/open").status_code == 404

    # Open household share link (empty recipient_emails) allows any allowlisted household user
    open_share = owner_client.post(
        f"/api/lessons/{child['id']}/share",
        json={"recipient_emails": [], "note": "Open family link", "include_trail": True},
    ).json()["share"]
    opened2 = kid2.post(f"/api/shares/{open_share['id']}/open").json()
    assert opened2["reused"] is False
    assert opened2["lesson"]["id"] not in {child["id"], cloned["id"]}
    assert len(opened2["lesson"]["breadcrumbs"]) == 1

    # Owner opening their own link gets their original lesson without cloning
    self_open = owner_client.post(f"/api/shares/{share['id']}/open").json()
    assert self_open["is_owner"] is True
    assert self_open["reused"] is True
    assert self_open["lesson"]["id"] == child["id"]

    # Deleting owner's original lesson leaves kid1's cloned copy & visual intact
    assert owner_client.delete(f"/api/lessons/{child['id']}").status_code == 200
    still_there = kid1.get(f"/api/lessons/{cloned['id']}")
    assert still_there.status_code == 200
    assert still_there.json()["lesson"]["artifacts"][0]["slug"] == "cidr-explorer"

    # Dismissing an inbox share hides it without opening
    share2 = owner_client.post(
        f"/api/lessons/{root['id']}/share",
        json={"recipient_emails": ["member@example.com"], "note": "Optional read"},
    ).json()["share"]
    assert len(kid1.get("/api/shares/inbox").json()["shares"]) == 1
    assert kid1.post(f"/api/shares/{share2['id']}/dismiss").status_code == 200
    assert kid1.get("/api/shares/inbox").json()["shares"] == []


def test_learn_share_skips_nested_symlinks_and_supports_revocation(tmp_path: Path) -> None:
    settings = replace(
        make_settings(tmp_path),
        member_emails=frozenset({"member@example.com", "kid2@example.com"}),
    )
    app = create_learn_app(settings)
    signer = LearnTokenSigner(settings.app_secret_key)
    db = Database(settings.db_path)

    owner_client = TestClient(app, base_url="http://127.0.0.1:8190")
    assert owner_client.post("/api/auth/dev").status_code == 200
    owner_user = owner_client.get("/api/bootstrap").json()["user"]

    member = db.upsert_user(email="member@example.com", name="Member", role="member")
    member_client = TestClient(app, base_url="http://127.0.0.1:8190")
    member_client.cookies.set(signer.cookie_name, signer.sign({"uid": member["id"], "email": "member@example.com"}))

    lsn = owner_client.post("/api/lessons", json={"topic": "Symlink Safety", "domain_key": "tech"}).json()["lesson"]
    lsn_dir = settings.lesson_dir(owner_user["id"], lsn["id"])
    nested_dir = lsn_dir / "artifacts" / "demo-art" / "assets"
    nested_dir.mkdir(parents=True, exist_ok=True)
    (lsn_dir / "artifacts" / "demo-art" / "index.html").write_text("<h1>Demo</h1>", encoding="utf-8")
    (nested_dir / "safe.txt").write_text("safe-content", encoding="utf-8")

    host_secret = tmp_path / "outside-host.txt"
    host_secret.write_text("DO_NOT_COPY", encoding="utf-8")
    (nested_dir / "leak.txt").symlink_to(host_secret)

    # 1. Share copy skips nested symlink while copying safe nested files
    share = owner_client.post(
        f"/api/lessons/{lsn['id']}/share",
        json={"recipient_emails": ["member@example.com"], "note": "Check demo"},
    ).json()["share"]
    opened = member_client.post(f"/api/shares/{share['id']}/open")
    assert opened.status_code == 200
    cloned_id = opened.json()["lesson"]["id"]
    cloned_assets = settings.lesson_dir(member["id"], cloned_id) / "artifacts" / "demo-art" / "assets"
    assert (cloned_assets / "safe.txt").read_text(encoding="utf-8") == "safe-content"
    assert not (cloned_assets / "leak.txt").exists()

    # 2. Share revocation deletes the share, removes inbox entry, blocks future opens, preserves prior clones
    share_to_revoke = owner_client.post(
        f"/api/lessons/{lsn['id']}/share",
        json={"recipient_emails": ["member@example.com"], "note": "Will revoke"},
    ).json()["share"]
    assert len(member_client.get("/api/shares/inbox").json()["shares"]) == 1

    # Non-owner cannot revoke
    assert member_client.delete(f"/api/lessons/{lsn['id']}/shares/{share_to_revoke['id']}").status_code == 404
    # Owner revokes successfully
    rev = owner_client.delete(f"/api/lessons/{lsn['id']}/shares/{share_to_revoke['id']}")
    assert rev.status_code == 200
    assert rev.json() == {"ok": True}
    assert member_client.get("/api/shares/inbox").json()["shares"] == []
    assert member_client.post(f"/api/shares/{share_to_revoke['id']}/open").status_code == 404
    # Previously cloned lesson still exists
    assert member_client.get(f"/api/lessons/{cloned_id}").status_code == 200


def test_section_targeted_share_and_copy_on_open_study_margin_isolation(tmp_path: Path) -> None:
    """LEARN-1: target_section_id remaps cleanly on clone and section study-margin mutations stay strictly isolated."""
    settings = replace(
        make_settings(tmp_path),
        member_emails=frozenset({"member@example.com"}),
    )
    app = create_learn_app(settings)
    signer = LearnTokenSigner(settings.app_secret_key)
    db = Database(settings.db_path)

    owner = TestClient(app, base_url="http://127.0.0.1:8190")
    assert owner.post("/api/auth/dev").status_code == 200

    member_user = db.upsert_user(email="member@example.com", name="Son", role="member")
    member = TestClient(app, base_url="http://127.0.0.1:8190")
    member.cookies.set(signer.cookie_name, signer.sign({"uid": member_user["id"], "email": "member@example.com"}))

    # Owner creates a lesson with a focused expansion & personal section card on section 2
    lsn = owner.post("/api/lessons", json={"topic": "Gothic Flying Buttress", "domain_key": "architecture"}).json()[
        "lesson"
    ]
    assert len(lsn["sections"]) >= 2
    owner_sec = lsn["sections"][1]

    owner_exp = owner.post(
        f"/api/lessons/{lsn['id']}/sections/{owner_sec['id']}/expand",
        json={"focus": "Why add stone pinnacles?"},
    )
    assert owner_exp.status_code == 200

    owner_card = owner.post(
        "/api/cards",
        json={
            "front": "Owner's personal buttress card",
            "back": "Owner answer",
            "lesson_id": lsn["id"],
            "section_id": owner_sec["id"],
        },
    ).json()["card"]
    assert owner_card["section_id"] == owner_sec["id"]

    # Owner shares anchored to section 2
    share = owner.post(
        f"/api/lessons/{lsn['id']}/share",
        json={
            "recipient_emails": ["member@example.com"],
            "note": "Check section 2!",
            "target_section_id": owner_sec["id"],
        },
    ).json()["share"]
    assert share["target_section_id"] == owner_sec["id"]

    # Member opens share -> gets copy-on-open clone with remapped target_section_id and zero owner cards
    opened = member.post(f"/api/shares/{share['id']}/open")
    assert opened.status_code == 200
    body = opened.json()
    cloned = body["lesson"]
    assert cloned["id"] != lsn["id"]
    cloned_sec = cloned["sections"][1]
    assert cloned_sec["id"] != owner_sec["id"]
    assert body["target_section_id"] == cloned_sec["id"]
    assert cloned["cards"] == []
    assert len(cloned_sec["expansions"]) == 1
    assert cloned_sec["expansions"][0]["prompt_focus"] == "Why add stone pinnacles?"

    # Member captures a personal focused expansion & section-anchored card on their cloned copy
    mem_exp = member.post(
        f"/api/lessons/{cloned['id']}/sections/{cloned_sec['id']}/expand",
        json={"focus": "How did masons judge the flyer angle?"},
    )
    assert mem_exp.status_code == 200
    assert mem_exp.json()["reused"] is False

    mem_card = member.post(
        "/api/cards",
        json={
            "front": "Son's own card for section 2",
            "back": "Son's own answer",
            "lesson_id": cloned["id"],
            "section_id": cloned_sec["id"],
        },
    ).json()["card"]
    assert mem_card["lesson_id"] == cloned["id"]
    assert mem_card["section_id"] == cloned_sec["id"]

    # Crafted cross-user card creation referencing owner's lesson/section cannot attach to owner's lesson
    crafted = member.post(
        "/api/cards",
        json={
            "front": "Cross-user attempt",
            "back": "Should not link to owner",
            "lesson_id": lsn["id"],
            "section_id": owner_sec["id"],
        },
    ).json()["card"]
    assert crafted["lesson_id"] is None
    assert crafted["section_id"] == ""

    # Owner's lesson, expansions, and flashcards are completely unmutated
    owner_refreshed = owner.get(f"/api/lessons/{lsn['id']}").json()["lesson"]
    assert len(owner_refreshed["sections"][1]["expansions"]) == 1
    assert owner_refreshed["sections"][1]["expansions"][0]["prompt_focus"] == "Why add stone pinnacles?"
    assert [c["id"] for c in owner_refreshed["cards"]] == [owner_card["id"]]

    # Owner adding a new expansion & card does not mutate member's cloned copy
    assert owner.post(
        f"/api/lessons/{lsn['id']}/sections/{owner_sec['id']}/expand",
        json={"focus": "Owner follow-up"},
    ).status_code == 200
    member_refreshed = member.get(f"/api/lessons/{cloned['id']}").json()["lesson"]
    assert len(member_refreshed["sections"][1]["expansions"]) == 2
    assert all(e["prompt_focus"] != "Owner follow-up" for e in member_refreshed["sections"][1]["expansions"])
    assert [c["id"] for c in member_refreshed["cards"]] == [mem_card["id"]]


def test_polish_learn2_sent_shares_status_opened_at_and_revocation(tmp_path: Path) -> None:
    """POLISH-LEARN-2: Sent shares endpoint exposes opened_at/dismissed_at/open-link accepts and clean revocation."""
    settings = replace(
        make_settings(tmp_path),
        member_emails=frozenset({"kid1@example.com", "kid2@example.com"}),
    )
    app = create_learn_app(settings)
    signer = LearnTokenSigner(settings.app_secret_key)
    db = Database(settings.db_path)

    owner = TestClient(app, base_url="http://127.0.0.1:8190")
    assert owner.post("/api/auth/dev").status_code == 200

    def _client_for(email: str, name: str) -> TestClient:
        u = db.upsert_user(email=email, name=name, role="member")
        c = TestClient(app, base_url="http://127.0.0.1:8190")
        c.cookies.set(signer.cookie_name, signer.sign({"uid": u["id"], "email": email}))
        return c

    kid1 = _client_for("kid1@example.com", "Kid One")
    kid2 = _client_for("kid2@example.com", "Kid Two")

    lsn = owner.post("/api/lessons", json={"topic": "Roman Aqueducts", "domain_key": "history"}).json()["lesson"]
    sec1 = lsn["sections"][1]

    # Initially zero sent shares; non-owner receives 404
    assert owner.get(f"/api/lessons/{lsn['id']}/shares").json() == {"shares": []}
    assert kid1.get(f"/api/lessons/{lsn['id']}/shares").status_code == 404

    # 1. Create targeted share anchored to section 2 for both kids + open link share
    targeted = owner.post(
        f"/api/lessons/{lsn['id']}/share",
        json={
            "recipient_emails": ["kid1@example.com", "kid2@example.com"],
            "note": "Look at the gradient math",
            "target_section_id": sec1["id"],
        },
    ).json()["share"]
    assert targeted["target_section_heading"] == sec1["heading"]

    open_link = owner.post(
        f"/api/lessons/{lsn['id']}/share",
        json={"recipient_emails": [], "note": "Open household copy"},
    ).json()["share"]

    # Before anyone opens, both recipients are pending with empty opened_at
    sent_before = owner.get(f"/api/lessons/{lsn['id']}/shares").json()["shares"]
    assert len(sent_before) == 2
    t_before = next(s for s in sent_before if s["id"] == targeted["id"])
    assert t_before["target_section_heading"] == sec1["heading"]
    assert f"#share={targeted['id']}" in t_before["share_url"]
    assert t_before["opened_count"] == 0
    assert {r["email"]: r["status"] for r in t_before["recipient_statuses"]} == {
        "kid1@example.com": "pending",
        "kid2@example.com": "pending",
    }
    assert all(r["opened_at"] == "" for r in t_before["recipient_statuses"])

    # 2. kid1 opens targeted share; kid2 dismisses targeted share and opens the open household link
    opened_res = kid1.post(f"/api/shares/{targeted['id']}/open")
    assert opened_res.status_code == 200
    cloned_kid1_id = opened_res.json()["lesson"]["id"]

    assert kid2.post(f"/api/shares/{targeted['id']}/dismiss").status_code == 200
    assert kid2.post(f"/api/shares/{open_link['id']}/open").status_code == 200

    # Sent shares now accurately report opened_at, dismissed_at, and open_link_accepts
    sent_after = owner.get(f"/api/lessons/{lsn['id']}/shares").json()["shares"]
    t_after = next(s for s in sent_after if s["id"] == targeted["id"])
    by_email = {r["email"]: r for r in t_after["recipient_statuses"]}
    assert by_email["kid1@example.com"]["status"] == "opened"
    assert by_email["kid1@example.com"]["opened_at"] != ""
    assert by_email["kid1@example.com"]["name"] == "Kid One"
    assert by_email["kid2@example.com"]["status"] == "dismissed"
    assert by_email["kid2@example.com"]["dismissed_at"] != ""
    assert t_after["opened_count"] == 1

    o_after = next(s for s in sent_after if s["id"] == open_link["id"])
    assert o_after["recipient_statuses"] == []
    assert len(o_after["open_link_accepts"]) == 1
    assert o_after["open_link_accepts"][0]["email"] == "kid2@example.com"
    assert o_after["open_link_accepts"][0]["opened_at"] != ""
    assert o_after["opened_count"] == 1

    # 3. Revoking targeted share removes it from sent list, blocks future opens, preserves kid1's clone
    assert owner.delete(f"/api/lessons/{lsn['id']}/shares/{targeted['id']}").status_code == 200
    remaining = owner.get(f"/api/lessons/{lsn['id']}/shares").json()["shares"]
    assert [s["id"] for s in remaining] == [open_link["id"]]
    assert kid2.post(f"/api/shares/{targeted['id']}/open").status_code == 404
    assert kid1.get(f"/api/lessons/{cloned_kid1_id}").status_code == 200
