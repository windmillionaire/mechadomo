"""Automated tests for Picks (UX/autofill hygiene, API, trails, verification, and sync hooks)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from toolbox_core.agent_runner import ToolboxAgentRunner
from toolbox_core.testing import assert_toolbox_app_contract
from toolbox_core.ui import get_ui_version_hash

from app.agent_runner import PicksAgentRunner, extract_proposals
from app.config import Settings
from app.main import create_app, get_app_static_hash
from app.media_verify import verify_book_open_library, verify_movie_tmdb
from app.prompts import write_workspace_context

APP_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "app_key": "picks",
        "app_name": "Picks",
        "tagline": "Test workspace",
        "origin": "http://127.0.0.1:8200",
        "port": 8200,
        "app_secret_key": "a" * 64,
        "google_oauth_client_id": "test-client.apps.googleusercontent.com",
        "admin_emails": frozenset({"admin@example.com"}),
        "member_emails": frozenset(),
        "allowlist_file": None,
        "wake_origin": "",
        "base_domain": "",
        "dev_bypass_email": "",
        "data_dir": tmp_path / "data",
        "db_path": tmp_path / "data" / "picks.db",
        "activity_file": tmp_path / "data" / ".last-active",
        "gemini_api_key": "",
        "tmdb_api_key": "",
        "youtube_api_key": "",
        "admin_gemini_dir": tmp_path / "empty-gemini",
    }
    defaults.update(overrides)
    return Settings(**defaults)


def test_ux_and_autofill_hygiene() -> None:
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="picks",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
    )
    static_dir = APP_DIR / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    combined = (html + "\n" + js).lower()
    for banned in ("rabbit hole", "rabbit-hole", "gemini-helium"):
        assert banned not in combined
    for glyph in ("←", "→", "↑", "↓", "↗", "‹", "›", "&larr;", "&rarr;", "&darr;", "&rsaquo;", "\\u2197", "\\u203a"):
        assert glyph not in html.lower() and glyph not in js.lower(), f"Found unaligned Unicode arrow {glyph!r}"


def test_healthz_public_config_and_me_auth_boundary(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)

    hz = client.get("/healthz")
    assert hz.status_code == 200
    assert hz.json() == {"ok": True, "app": "picks"}

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    assert pub.json()["app_key"] == "picks"
    assert pub.json()["app_name"] == "Picks"

    assert client.get("/api/me").status_code == 401


def test_library_crud_csv_and_taste_summary(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "admin@example.com"
    assert "suite_apps" in me.json()["suite"]

    # Add book & movie
    r1 = client.post(
        "/api/library",
        json={
            "medium": "book",
            "title": "The Friends of Eddie Coyle",
            "creator": "George V. Higgins",
            "release_year": 1970,
            "genres": ["Crime"],
            "subgenre": "Boston noir",
            "status": "consumed",
            "rating": "Great",
        },
    )
    assert r1.status_code == 200
    item_id = r1.json()["item"]["id"]
    assert r1.json()["created"] is True

    # CSV import
    csv_payload = (
        "Title,Author,Release Year,Genre,Subgenre,Read,Rating\n"
        "Pachinko,Min Jin Lee,2017,Fiction,Historical fiction,true,Great\n"
        "The Dry,Jane Harper,2016,Crime,Rural mystery,false,\n"
    )
    imp = client.post("/api/library/import-csv", json={"medium": "book", "csv_text": csv_payload})
    assert imp.status_code == 200
    assert imp.json()["created"] == 2

    # Taste summary reflects ratings & genres
    taste = client.get("/api/taste?medium=book")
    assert taste.status_code == 200
    t = taste.json()["taste"]
    assert t["total"] == 3
    assert t["counts"]["consumed"] == 2
    assert t["counts"]["want"] == 1
    assert t["ratings"]["Great"] == 2

    # Taste notes save
    notes_res = client.put(
        "/api/taste/notes",
        json={"medium": "book", "notes": "Love tight procedural dialogue."},
    )
    assert notes_res.status_code == 200
    assert "procedural" in notes_res.json()["notes"]

    # Patch & export CSV/JSON
    patched = client.patch(f"/api/library/{item_id}", json={"notes": "All-time favorite"})
    assert patched.status_code == 200
    assert patched.json()["item"]["notes"] == "All-time favorite"

    exp_csv = client.get("/api/export?format=csv&medium=book")
    assert exp_csv.status_code == 200
    assert "Pachinko" in exp_csv.text

    exp_json = client.get("/api/export?format=json")
    assert exp_json.status_code == 200
    assert len(exp_json.json()["books"]) == 3


def test_explore_trail_dedupe_and_shelf_toggle(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    # Mark one fallback book as already consumed and one as want
    client.post(
        "/api/library",
        json={
            "medium": "book",
            "title": "The Hot Rock",
            "creator": "Donald E. Westlake",
            "status": "consumed",
            "rating": "Great",
        },
    )
    client.post(
        "/api/library",
        json={
            "medium": "book",
            "title": "Piranesi",
            "creator": "Susanna Clarke",
            "status": "want",
        },
    )

    # Start exploration without include_shelf -> neither Hot Rock nor Piranesi should appear
    res = client.post(
        "/api/explore/start",
        json={
            "medium": "book",
            "genre": "Crime",
            "refiners": {"include_shelf": False},
            "verify_external": False,
        },
    )
    assert res.status_code == 200
    step = res.json()["active_step"]
    titles = [p["title"] for p in step["picks"]]
    assert "The Hot Rock" not in titles
    assert "Piranesi" not in titles
    assert "The Gone World" in titles
    assert len(step["pivot_chips"]) >= 3

    # Start with include_shelf=True -> Piranesi surfaces tagged on_shelf=True, Hot Rock still excluded
    res2 = client.post(
        "/api/explore/start",
        json={
            "medium": "book",
            "genre": "Fantasy",
            "refiners": {"include_shelf": True},
            "verify_external": False,
        },
    )
    assert res2.status_code == 200
    picks2 = res2.json()["active_step"]["picks"]
    by_title = {p["title"]: p for p in picks2}
    assert "The Hot Rock" not in by_title
    assert by_title["Piranesi"]["on_shelf"] is True

    # Branch / refine trail creates child step with breadcrumb lineage
    trail_id = res.json()["trail"]["id"]
    ref = client.post(
        "/api/explore/refine",
        json={
            "trail_id": trail_id,
            "parent_step_id": step["id"],
            "anchor_title": "The Gone World",
            "label": "Like The Gone World",
            "steer_prompt": "Darker & more procedural",
            "verify_external": False,
        },
    )
    assert ref.status_code == 200
    assert len(ref.json()["trail"]["steps"]) == 2
    assert ref.json()["active_step"]["parent_step_id"] == step["id"]

    # Deep look endpoint
    dl = client.post(
        "/api/explore/deep-look",
        json={"medium": "book", "title": "The Gone World", "creator": "Tom Sweterlitsch"},
    )
    assert dl.status_code == 200
    assert dl.json()["deep_look"]["pitch"]


def test_sync_hook_writeback_only_for_consumed(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    hook_file = data_dir / "custom_sync_hook.py"
    hook_file.write_text(
        """
CONNECTOR_INFO = {"name": "Mock External", "writeback_policy": "consumed_only"}
PUSHED = []

def check_ready():
    return {"ready": True, "detail": "ok"}

def push_items(items, *, db_path, user_email):
    out = []
    for it in items:
        PUSHED.append((it["id"], it["title"], it["status"], it["rating"]))
        out.append({
            "item_id": it["id"],
            "status": "synced",
            "external_id": "hash:1234567890ab",
            "external_url": "https://example.test/pages/abc",
        })
    return out

def pull_items(*, db_path, user_email, full=False):
    return {"ok": True, "fetched": 2, "created": 1, "updated": 1, "full": full}
""".strip()
        + "\n",
        encoding="utf-8",
    )

    app = create_app(
        settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"),
        sync_debounce_seconds=60.0,  # hold timer so we test explicit flush deterministically
    )
    client = TestClient(app)

    # Want MUST NOT queue writeback
    w = client.post(
        "/api/library",
        json={"medium": "movie", "title": "Thief", "creator": "Michael Mann", "status": "want"},
    )
    assert w.status_code == 200
    assert w.json()["sync_queued"] is False
    assert w.json()["item"]["external_sync_status"] == ""

    # Pass MUST NOT queue writeback
    p = client.post(
        "/api/library",
        json={"medium": "movie", "title": "Skip Me", "status": "passed", "pass_reason": "not_taste"},
    )
    assert p.status_code == 200
    assert p.json()["sync_queued"] is False

    # Consumed + Rating MUST queue writeback
    c = client.post(
        "/api/library",
        json={
            "medium": "movie",
            "title": "Prisoners",
            "creator": "Denis Villeneuve",
            "status": "consumed",
            "rating": "Great",
        },
    )
    assert c.status_code == 200
    assert c.json()["sync_queued"] is True
    assert c.json()["item"]["external_sync_status"] == "pending"
    cid = c.json()["item"]["id"]

    # Flush pushes only the consumed item and records external_id/url
    fl = client.post("/api/sync/flush")
    assert fl.status_code == 200
    assert fl.json()["result"]["synced"] == 1

    lib = client.get("/api/library?medium=movie&status=consumed")
    item = [x for x in lib.json()["items"] if x["id"] == cid][0]
    assert item["external_sync_status"] == "synced"
    assert item["external_id"] == "hash:1234567890ab"
    assert item["external_url"] == "https://example.test/pages/abc"

    # Pull endpoint works
    pull = client.post("/api/sync/pull", json={"full": False})
    assert pull.status_code == 200
    assert pull.json()["result"]["fetched"] == 2


def test_media_verifiers_mocked() -> None:
    ol_resp = MagicMock(status_code=200)
    ol_resp.json.return_value = {
        "docs": [
            {
                "title": "The Gone World",
                "author_name": ["Tom Sweterlitsch"],
                "first_publish_year": 2018,
                "cover_i": 823456,
                "number_of_pages_median": 383,
            }
        ]
    }
    with patch("app.media_verify.requests.get", return_value=ol_resp):
        info = verify_book_open_library("The Gone World", "Tom Sweterlitsch")
        assert info["verified"] is True
        assert info["cover_url"] == "https://covers.openlibrary.org/b/id/823456-M.jpg"
        assert info["runtime_or_pages"] == "~383 pp."

    tmdb_search = MagicMock(status_code=200)
    tmdb_search.json.return_value = {
        "results": [{"id": 146233, "title": "Prisoners", "release_date": "2013-09-19"}]
    }
    tmdb_detail = MagicMock(status_code=200)
    tmdb_detail.json.return_value = {
        "id": 146233,
        "title": "Prisoners",
        "release_date": "2013-09-19",
        "runtime": 153,
        "poster_path": "/uhviyknTT5cEQXbn6vWIqfM4vGm.jpg",
        "credits": {"crew": [{"job": "Director", "name": "Denis Villeneuve"}]},
        "videos": {
            "results": [
                {"site": "YouTube", "type": "Trailer", "official": True, "key": "bpXfcTF6iVk"}
            ]
        },
        "genres": [{"name": "Drama"}, {"name": "Thriller"}],
    }
    with patch("app.media_verify.requests.get", side_effect=[tmdb_search, tmdb_detail]):
        m_info = verify_movie_tmdb("Prisoners", "Denis Villeneuve", 2013, tmdb_key="test-v3-key")
        assert m_info["verified"] is True
        assert m_info["creator"] == "Denis Villeneuve"
        assert m_info["runtime_or_pages"] == "2h 33m"
        assert m_info["trailer_url"] == "https://www.youtube.com/watch?v=bpXfcTF6iVk"
        assert "w342" in m_info["cover_url"]


def test_library_per_status_genre_counts(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    # 2 read Sci-Fi books, 1 unread Thriller book
    for title, genres, status, rating in [
        ("Dune", ["Sci-Fi"], "consumed", "Great"),
        ("Hyperion", ["Sci-Fi"], "consumed", "Good"),
        ("Rogue Male", ["Thriller"], "want", ""),
    ]:
        r = client.post(
            "/api/library",
            json={"medium": "book", "title": title, "genres": genres, "status": status, "rating": rating},
        )
        assert r.status_code == 200

    want_res = client.get("/api/library?medium=book&status=want")
    assert want_res.status_code == 200
    assert want_res.json()["genres"] == [{"name": "Thriller", "count": 1}]

    consumed_res = client.get("/api/library?medium=book&status=consumed")
    assert consumed_res.status_code == 200
    assert consumed_res.json()["genres"] == [{"name": "Sci-Fi", "count": 2}]

    great_res = client.get("/api/library?medium=book&status=consumed&rating=Great")
    assert great_res.status_code == 200
    assert great_res.json()["genres"] == [{"name": "Sci-Fi", "count": 1}]

    taste_res = client.get("/api/taste?medium=book")
    assert taste_res.status_code == 200
    gbs = taste_res.json()["taste"]["genres_by_status"]
    assert gbs["want"] == [{"name": "Thriller", "count": 1}]
    assert gbs["consumed"] == [{"name": "Sci-Fi", "count": 2}]
    assert gbs["all"] == [{"name": "Sci-Fi", "count": 2}, {"name": "Thriller", "count": 1}]


def test_admin_uses_agy_subscription_and_member_uses_gemini_api(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    fake_deal = {
        "trail_title": "Cold War Espionage",
        "picks": [
            {
                "title": t,
                "creator": "John le Carré",
                "translator": "",
                "release_year": 1963,
                "genres": ["Thriller"],
                "subgenre": "Cold War espionage",
                "description": "A burnt-out British agent takes one last assignment in East Berlin.",
                "why_it_fits": "Taut, unsentimental tradecraft.",
                "vibe_tags": ["Bleak", "Tradecraft"],
                "runtime_or_pages": "~240 pp.",
            }
            for t in (
                "The Spy Who Came in from the Cold",
                "Tinker Tailor Soldier Spy",
                "The Looking Glass War",
                "Smiley's People",
            )
        ],
        "pivot_chips": ["Bleaker", "Modern era", "Non-English"],
    }

    with (
        patch("app.picks_ai.call_agy_json", return_value=(fake_deal, "gemini-helium-medium")) as mock_agy,
        patch("app.picks_ai.call_gemini_json", return_value=(fake_deal, "gemini-helium")) as mock_api,
    ):
        res = client.post(
            "/api/explore/start",
            json={"medium": "book", "genre": "Thriller", "verify_external": False},
        )
        assert res.status_code == 200
        assert mock_agy.call_count == 1
        assert mock_api.call_count == 0
        assert res.json()["active_step"]["model_used"] == "gemini-helium-medium"

    # Member (or admin_auth_mode=api_key) routes to Gemini API, never agy subscription
    from dataclasses import replace

    member_settings = replace(
        _make_settings(tmp_path / "m", dev_bypass_email="member@example.com"),
        member_emails=frozenset({"member@example.com"}),
    )
    member_client = TestClient(create_app(settings=member_settings))
    with (
        patch("app.picks_ai.call_agy_json", return_value=(fake_deal, "gemini-helium-medium")) as mock_agy2,
        patch("app.picks_ai.call_gemini_json", return_value=(fake_deal, "gemini-helium")) as mock_api2,
    ):
        res2 = member_client.post(
            "/api/explore/start",
            json={"medium": "book", "genre": "Thriller", "verify_external": False},
        )
        assert res2.status_code == 200
        assert mock_agy2.call_count == 0
        assert mock_api2.call_count == 1


def test_full_exclusions_include_want_and_topup_fills_four_picks(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    # Seed 2 consumed + 2 want Horror movies and an existing trail title
    for title, status, rating in [
        ("The Thing", "consumed", "Great"),
        ("Hereditary", "consumed", "Great"),
        ("Cemetery Man", "want", ""),
        ("Deep Red", "want", ""),
    ]:
        client.post(
            "/api/library",
            json={"medium": "movie", "title": title, "genres": ["Horror"], "status": status, "rating": rating},
        )

    def _mk(title: str) -> dict[str, Any]:
        return {
            "title": title,
            "creator": "Director",
            "translator": "",
            "release_year": 1995,
            "genres": ["Horror"],
            "subgenre": "Atmospheric horror",
            "description": "Premise.",
            "why_it_fits": "Fits.",
            "vibe_tags": ["Bleak"],
            "runtime_or_pages": "1h 40m",
        }

    # Pass 1 returns 3 collisions (The Thing, Cemetery Man, Deep Red) + 1 fresh pick -> triggers top-up!
    pass1 = {
        "trail_title": "Italian Gothic & Giallo",
        "picks": [_mk("The Thing"), _mk("Cemetery Man"), _mk("Deep Red"), _mk("When Evil Lurks")],
        "pivot_chips": ["1970s", "Folk horror", "Faster"],
    }
    pass2 = {
        "trail_title": "Italian Gothic & Giallo",
        "picks": [_mk("Possession"), _mk("Cure"), _mk("The Wailing"), _mk("Pulse")],
        "pivot_chips": ["1970s", "Folk horror", "Faster"],
    }
    seen_prompts: list[str] = []

    def _fake_agy(*_args: Any, **kwargs: Any) -> tuple[dict[str, Any], str]:
        seen_prompts.append(str(kwargs.get("user_prompt") or ""))
        return (pass1 if len(seen_prompts) == 1 else pass2), "gemini-helium-medium"

    with patch("app.picks_ai.call_agy_json", side_effect=_fake_agy):
        res = client.post(
            "/api/explore/start",
            json={
                "medium": "movie",
                "genre": "Horror",
                "refiners": {"include_shelf": False},
                "verify_external": False,
            },
        )
    assert res.status_code == 200
    assert len(seen_prompts) == 2
    # Both consumed AND want movies must be in the prompt's exclusion list when include_shelf=False
    assert "The Thing" in seen_prompts[0]
    assert "Cemetery Man" in seen_prompts[0]
    assert "Deep Red" in seen_prompts[0]
    # Top-up prompt lists the already-picked & collided titles and yields 4 full picks
    assert "When Evil Lurks" in seen_prompts[1]
    assert "Cemetery Man" in seen_prompts[1]
    titles = [p["title"] for p in res.json()["active_step"]["picks"]]
    assert len(titles) == 4
    assert titles == ["When Evil Lurks", "Possession", "Cure", "The Wailing"]

    # Starting a second Horror trail passes the prior trail title so angles stay distinct
    seen_prompts.clear()
    with patch("app.picks_ai.call_agy_json", side_effect=_fake_agy):
        res2 = client.post(
            "/api/explore/start",
            json={"medium": "movie", "genre": "Horror", "verify_external": False},
        )
    assert res2.status_code == 200
    assert "Italian Gothic & Giallo" in seen_prompts[0]


def test_quick_add_researches_with_helium_and_syncs_want_and_consumed(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    hook_file = data_dir / "custom_sync_hook.py"
    hook_file.write_text(
        """
CONNECTOR_INFO = {"name": "Mock Sync"}
PUSHED = []

def check_ready():
    return {"ready": True, "detail": "ok"}

def push_items(items, *, db_path, user_email):
    out = []
    for it in items:
        PUSHED.append((it["title"], it["status"], it["rating"], it["creator"], it["release_year"]))
        out.append({
            "item_id": it["id"],
            "status": "synced",
            "external_id": f"hash:{it['id'][-12:]}",
            "external_url": "https://example.test/pages/item",
        })
    return out
""".strip()
        + "\n",
        encoding="utf-8",
    )

    app = create_app(
        settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"),
        sync_debounce_seconds=60.0,
    )
    client = TestClient(app)

    researched_movie = {
        "title": "The Wailing",
        "creator": "Na Hong-jin",
        "translator": "",
        "release_year": 2016,
        "genres": ["Horror", "Thriller"],
        "subgenre": "Rural supernatural mystery",
        "description": "A small Korean mountain village is struck by a wave of mysterious violence.",
        "runtime_or_pages": "2h 36m",
    }

    with patch("app.picks_ai.call_agy_json", return_value=(researched_movie, "gemini-helium-medium")) as mock_agy:
        r_want = client.post(
            "/api/library/quick-add",
            json={
                "medium": "movie",
                "title": "the wailing",
                "status": "want",
                "rating": "",
                "verify_external": False,
            },
        )
    assert r_want.status_code == 200
    assert mock_agy.call_count == 1
    body = r_want.json()
    assert body["sync_queued"] is True
    assert body["item"]["title"] == "The Wailing"
    assert body["item"]["creator"] == "Na Hong-jin"
    assert body["item"]["release_year"] == 2016
    assert body["item"]["status"] == "want"
    assert body["item"]["external_sync_status"] == "pending"

    # Flushing sync pushes the quick-added 'want' item cleanly!
    fl = client.post("/api/sync/flush")
    assert fl.status_code == 200
    assert fl.json()["result"]["synced"] == 1

    lib = client.get("/api/library?medium=movie&status=want")
    assert lib.json()["items"][0]["external_sync_status"] == "synced"


def test_quick_add_multipart_auto_medium_and_image_saves_directly(tmp_path: Path) -> None:
    import base64

    app = create_app(
        settings=_make_settings(
            tmp_path,
            dev_bypass_email="admin@example.com",
            gemini_api_key="test-gemini-key",
            admin_auth_mode="api_key",
        )
    )
    client = TestClient(app)

    # Empty multipart payload rejected with 400
    assert client.post("/api/library/quick-add", data={"medium": "auto", "query": ""}).status_code == 400

    # Auto-detect book from URL/query + save directly as consumed + Great
    fake_book = {
        "medium": "book",
        "title": "Piranesi",
        "creator": "Susanna Clarke",
        "translator": "",
        "release_year": 2020,
        "genres": ["Fantasy"],
        "subgenre": "Labyrinthine mystery",
        "description": "An explorer maps an infinite house of halls and tides.",
        "runtime_or_pages": "~272 pp.",
    }
    with patch("app.picks_ai.extract_structured_json", return_value=fake_book) as mock_ext:
        res_book = client.post(
            "/api/library/quick-add",
            data={
                "medium": "auto",
                "query": "https://www.goodreads.com/book/show/50202953-piranesi",
                "status": "consumed",
                "rating": "Great",
                "verify_external": "false",
            },
        )
    assert res_book.status_code == 200
    assert mock_ext.call_count == 1
    saved_book = res_book.json()["item"]
    assert saved_book["medium"] == "book"
    assert saved_book["title"] == "Piranesi"
    assert saved_book["status"] == "consumed"
    assert saved_book["rating"] == "Great"
    assert client.get("/api/library?medium=book&status=consumed").json()["total"] == 1

    # Multimodal poster upload with medium=auto detects movie & saves directly
    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    fake_movie = {
        "medium": "movie",
        "title": "Decision to Leave",
        "creator": "Park Chan-wook",
        "translator": "",
        "release_year": 2022,
        "genres": ["Mystery", "Thriller"],
        "subgenre": "Obsessive neo-noir",
        "description": "A detective investigates a mountain death and becomes fixated on the widow.",
        "runtime_or_pages": "2h 18m",
    }
    with patch("app.picks_ai.extract_structured_json", return_value=fake_movie) as mock_img:
        res_movie = client.post(
            "/api/library/quick-add",
            data={"medium": "auto", "status": "want", "verify_external": "false"},
            files={"file": ("poster.png", tiny_png, "image/png")},
        )
    assert res_movie.status_code == 200
    assert mock_img.call_args.kwargs["media_bytes"] == tiny_png
    saved_movie = res_movie.json()["item"]
    assert saved_movie["medium"] == "movie"
    assert saved_movie["title"] == "Decision to Leave"
    assert saved_movie["status"] == "want"
    assert client.get("/api/library?medium=movie&status=want").json()["total"] == 1


def test_research_preview_text_and_multimodal_without_saving(tmp_path: Path) -> None:
    import base64

    app = create_app(
        settings=_make_settings(
            tmp_path,
            dev_bypass_email="admin@example.com",
            gemini_api_key="test-gemini-key",
            admin_auth_mode="api_key",
        )
    )
    client = TestClient(app)

    # 1. Empty payload rejected with 400
    empty_res = client.post("/api/library/research-preview", data={"medium": "auto", "query": ""})
    assert empty_res.status_code == 400

    # 2. Text / URL research preview uses extract_structured_json, detects medium, does NOT save to DB
    fake_book = {
        "medium": "book",
        "title": "Piranesi",
        "creator": "Susanna Clarke",
        "translator": "",
        "release_year": 2020,
        "genres": ["Fantasy", "Mystery"],
        "subgenre": "Labyrinthine literary fantasy",
        "description": "A gentle scholar explores an infinite house of classical halls and tidal oceans.",
        "runtime_or_pages": "~272 pp.",
    }
    with patch("app.picks_ai.extract_structured_json", return_value=fake_book) as mock_ext:
        res_txt = client.post(
            "/api/library/research-preview",
            data={
                "medium": "auto",
                "query": "https://www.goodreads.com/book/show/50202953-piranesi",
                "verify_external": "false",
            },
        )
    assert res_txt.status_code == 200
    assert mock_ext.call_count == 1
    body_txt = res_txt.json()
    assert body_txt["item"]["medium"] == "book"
    assert body_txt["item"]["title"] == "Piranesi"
    assert body_txt["item"]["creator"] == "Susanna Clarke"
    assert body_txt["item"]["release_year"] == 2020
    assert body_txt["item"]["genres"] == ["Fantasy", "Mystery"]
    assert body_txt["item"]["runtime_or_pages"] == "~272 pp."
    # Nothing saved yet!
    assert client.get("/api/library?medium=book").json()["total"] == 0

    # 3. Multimodal poster/screenshot upload passes media bytes to extract_structured_json & detects movie
    tiny_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    fake_movie = {
        "medium": "movie",
        "title": "Decision to Leave",
        "creator": "Park Chan-wook",
        "translator": "",
        "release_year": 2022,
        "genres": ["Mystery", "Thriller"],
        "subgenre": "Obsessive neo-noir",
        "description": "An insomniac detective grows fixated on the enigmatic widow at the center of a mountain death.",
        "runtime_or_pages": "2h 18m",
    }
    with patch("app.picks_ai.extract_structured_json", return_value=fake_movie) as mock_img:
        res_img = client.post(
            "/api/library/research-preview",
            data={"medium": "auto", "verify_external": "false"},
            files={"file": ("poster.png", tiny_png, "image/png")},
        )
    assert res_img.status_code == 200
    assert mock_img.call_count == 1
    assert mock_img.call_args.kwargs["media_bytes"] == tiny_png
    assert mock_img.call_args.kwargs["mime_type"] == "image/png"
    body_img = res_img.json()
    assert body_img["item"]["medium"] == "movie"
    assert body_img["item"]["title"] == "Decision to Leave"
    assert body_img["item"]["creator"] == "Park Chan-wook"
    assert body_img["item"]["release_year"] == 2022
    # Still nothing saved until user reviews & clicks Save!
    assert client.get("/api/library?medium=movie").json()["total"] == 0

    # 4. Unsupported file type surfaces ExtractionError status_code (400) cleanly
    bad_file = client.post(
        "/api/library/research-preview",
        data={"medium": "auto", "verify_external": "false"},
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_file.status_code == 400


def test_shared_ui_chassis_and_immutable_static_assets(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)

    ui_hash = get_ui_version_hash()
    app_hash = get_app_static_hash()

    idx = client.get("/")
    assert idx.status_code == 200
    assert idx.headers.get("cache-control") == "no-store"
    html_text = idx.text
    assert f'content="/_toolbox/ui/v/{ui_hash}"' in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/tokens.css" in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/advisor.css" in html_text
    assert f"/_toolbox/ui/v/{ui_hash}/ui.js" in html_text
    assert "#7a4424" in html_text and "#e8a57d" in html_text
    assert f"/static/v/{app_hash}/styles.css" in html_text
    assert f"/static/v/{app_hash}/app.js" in html_text
    assert "?v=" not in html_text

    # Shared battery assets serve immutably under /_toolbox/ui/v/<ui_hash>/
    for fname in ("tokens.css", "components.css", "advisor.css", "icons.svg", "ui.js", "sw-runtime.js"):
        r = client.get(f"/_toolbox/ui/v/{ui_hash}/{fname}")
        assert r.status_code == 200, f"Missing shared UI asset {fname}"
        assert "immutable" in (r.headers.get("cache-control") or "")

    # Versioned app assets serve immutably under /static/v/<app_hash>/
    for fname in ("styles.css", "app.js"):
        r = client.get(f"/static/v/{app_hash}/{fname}")
        assert r.status_code == 200
        assert "immutable" in (r.headers.get("cache-control") or "")


def test_sw_wake_portal_530_resilience(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)

    ui_hash = get_ui_version_hash()
    app_hash = get_app_static_hash()
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "no-store" in (sw.headers.get("cache-control") or "")
    assert "SHELL_CACHE" in sw.text
    assert f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js" in sw.text
    assert f"/static/v/{app_hash}/app.js" in sw.text
    assert "self.toolboxSw.init" in sw.text

    rt = client.get(f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js")
    assert rt.status_code == 200
    assert "530" in rt.text
    assert "opaqueredirect" in rt.text
    assert "/_toolbox/push/" in rt.text
    assert 'startsWith("/_toolbox/")' not in rt.text


def test_bootstrap_strict_401_and_authenticated_payload(tmp_path: Path) -> None:
    anon_client = TestClient(create_app(settings=_make_settings(tmp_path / "anon")))
    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = anon_client.get(path)
        assert resp.status_code == 401
        assert "suite" not in resp.text

    authed_client = TestClient(
        create_app(settings=_make_settings(tmp_path / "auth", dev_bypass_email="admin@example.com"))
    )
    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = authed_client.get(path)
        assert resp.status_code == 200
        assert resp.headers.get("cache-control") == "no-store"
        body = resp.json()
        assert body["authenticated"] is True
        assert body["user"]["email"] == "admin@example.com"
        assert body["user"]["is_admin"] is True
        assert body["app"]["key"] == "picks"
        assert "suite_apps" in body["suite"]
        assert body["ui_version"] == get_ui_version_hash()
        assert "sync" in body


def test_advisor_runner_feedback_proposals_and_10s_undo(tmp_path: Path) -> None:
    import time

    settings = _make_settings(tmp_path, dev_bypass_email="admin@example.com")
    runner = PicksAgentRunner(settings)
    assert isinstance(runner, ToolboxAgentRunner)
    assert runner.enable_feedback is True
    assert runner.write_manifest is True
    assert runner.proposal_fence_tag == "picks-proposal"

    # Workspace prompt includes required "title" field in picks-proposal contract
    ws = tmp_path / "ws"
    agents_md = write_workspace_context(
        ws,
        data_dir=settings.data_dir,
        medium="book",
        taste_summary={"total": 0},
    )
    md_text = agents_md.read_text(encoding="utf-8")
    assert '"title":' in md_text
    assert "picks-proposal" in md_text
    assert "save_want" in md_text

    # extract_proposals normalizes to Canonical Proposal Envelope v1 with title
    raw_out = (
        "Try this classic.\n\n"
        "```picks-proposal\n"
        '{"action": "save_want", "summary": "Save Piranesi", "payload": {"medium": "book", "title": "Piranesi"}}\n'
        "```"
    )
    clean, props = extract_proposals(raw_out)
    assert clean == "Try this classic."
    assert len(props) == 1
    assert props[0]["title"]
    assert props[0]["id"].startswith("prop_")
    assert props[0]["status"] == "pending"

    # Apply new save_want -> creates item -> 10s Undo deletes it cleanly
    app = create_app(settings=settings)
    client = TestClient(app)

    apply_res = client.post(
        "/api/advisor/apply-proposal",
        json={
            "title": "Save Piranesi to Books",
            "action": "save_want",
            "summary": "Save Piranesi to your Books shelf.",
            "payload": {
                "medium": "book",
                "title": "Piranesi",
                "creator": "Susanna Clarke",
                "release_year": 2020,
                "genres": ["Fantasy"],
            },
        },
    )
    assert apply_res.status_code == 200
    applied = apply_res.json()
    assert applied["ok"] is True
    assert applied["undoable"] is True
    assert applied["undo_window_seconds"] == 10.0
    prop_id = applied["proposal"]["id"]
    assert client.get("/api/library?medium=book").json()["total"] == 1

    undo_res = client.post(f"/api/advisor/proposals/{prop_id}/undo")
    assert undo_res.status_code == 200
    assert undo_res.json()["proposal"]["status"] == "undone"
    assert client.get("/api/library?medium=book").json()["total"] == 0

    # Apply log_consumed over an EXISTING 'want' item -> Undo restores 'want' status & empty rating
    seed = client.post(
        "/api/library",
        json={
            "medium": "movie",
            "title": "Thief",
            "creator": "Michael Mann",
            "status": "want",
            "notes": "Watch on Friday",
        },
    ).json()["item"]

    upd = client.post(
        "/api/advisor/apply-proposal",
        json={
            "title": "Log Thief as Watched",
            "action": "log_consumed",
            "summary": "Mark Thief as Watched (Great).",
            "payload": {
                "medium": "movie",
                "title": "Thief",
                "creator": "Michael Mann",
                "rating": "Great",
                "notes": "Masterpiece",
            },
        },
    )
    assert upd.status_code == 200
    upd_prop_id = upd.json()["proposal"]["id"]
    assert upd.json()["item"]["status"] == "consumed"
    assert upd.json()["item"]["rating"] == "Great"

    undo_upd = client.post(f"/api/advisor/proposals/{upd_prop_id}/undo")
    assert undo_upd.status_code == 200
    restored = [it for it in client.get("/api/library?medium=movie").json()["items"] if it["id"] == seed["id"]][0]
    assert restored["status"] == "want"
    assert restored["rating"] == ""
    assert restored["notes"] == "Watch on Friday"

    # Batch Apply + Dismiss endpoints
    batch = client.post(
        "/api/advisor/proposals/batch-apply",
        json={
            "proposals": [
                {
                    "id": "prop_batch_1",
                    "title": "Save The Gone World",
                    "action": "save_want",
                    "payload": {"medium": "book", "title": "The Gone World"},
                },
                {
                    "id": "prop_batch_2",
                    "title": "Save The Hot Rock",
                    "action": "save_want",
                    "payload": {"medium": "book", "title": "The Hot Rock"},
                },
            ]
        },
    )
    assert batch.status_code == 200
    assert batch.json()["count"] == 2
    assert client.get("/api/library?medium=book").json()["total"] == 2

    # Expired undo window returns 409 Conflict
    short_app = create_app(
        settings=_make_settings(tmp_path / "exp", dev_bypass_email="admin@example.com"),
        proposal_undo_window_seconds=0.02,
    )
    short_client = TestClient(short_app)
    exp_apply = short_client.post(
        "/api/advisor/apply-proposal",
        json={
            "title": "Save Short Window Book",
            "action": "save_want",
            "payload": {"medium": "book", "title": "Short Window"},
        },
    )
    assert exp_apply.status_code == 200
    time.sleep(0.05)
    exp_undo = short_client.post(f"/api/advisor/proposals/{exp_apply.json()['proposal']['id']}/undo")
    assert exp_undo.status_code == 409


def test_advisor_chat_sse_stream_persists_canonical_proposals_and_dismiss(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, dev_bypass_email="admin@example.com")

    class _FakeRunner(PicksAgentRunner):
        async def stream_turn(self, **_kwargs: Any):
            yield {"type": "status", "status": "running", "model": "mock-model"}
            yield {"type": "text_delta", "text": "Here is a sharp noir pick."}
            yield {"type": "proposal_building", "building": True, "count": 1, "titles": ["Save Thief"]}
            prop = {
                "id": "prop_sse_1",
                "title": "Save Thief to Movies",
                "action": "save_want",
                "summary": "Save Thief (1981) to your Movies shelf.",
                "payload": {"medium": "movie", "title": "Thief", "creator": "Michael Mann", "release_year": 1981},
                "undo_payload": None,
                "status": "pending",
                "applied_at": None,
                "meta": {"v": 1},
            }
            yield {"type": "proposals", "items": [prop], "malformed": [], "count": 1}
            yield {
                "type": "done",
                "clean_text": "Here is a sharp noir pick.",
                "content": "Here is a sharp noir pick.",
                "proposals": [prop],
                "malformed_proposals": [],
                "conversation_id": "conv_123",
                "model": "mock-model",
                "steps": [{"tool": "read_file", "label": "read_file: taste_context.json", "duration": 0.2}],
                "duration_seconds": 0.4,
                "elapsed_ms": 400,
            }

    app = create_app(settings=settings, agent_runner=_FakeRunner(settings))
    client = TestClient(app)

    thr = client.post("/api/advisor/threads", json={"medium": "movie", "title": "Curator Chat"}).json()["thread"]
    resp = client.post(
        f"/api/advisor/threads/{thr['id']}/chat",
        json={"message": "Recommend a neo-noir", "medium": "movie", "active_tab": "explore"},
    )
    assert resp.status_code == 200
    assert "event: text_delta" in resp.text
    assert "event: proposal_building" in resp.text
    assert "event: proposals" in resp.text
    assert "event: done" in resp.text
    assert "mock-model" in resp.text

    # Persisted thread has normalized proposal & dismiss persists across reloads
    loaded = client.get(f"/api/advisor/threads/{thr['id']}").json()["thread"]
    assistant_msg = [m for m in loaded["messages"] if m["role"] == "assistant"][0]
    assert assistant_msg["model_used"] == "mock-model"
    assert assistant_msg["proposals"][0]["id"] == "prop_sse_1"
    assert assistant_msg["proposals"][0]["title"] == "Save Thief to Movies"

    dis = client.post("/api/advisor/proposals/dismiss", json={"proposal_id": "prop_sse_1"})
    assert dis.status_code == 200
    assert dis.json()["count"] == 1
    reloaded = client.get(f"/api/advisor/threads/{thr['id']}").json()["thread"]
    reloaded_msg = [m for m in reloaded["messages"] if m["role"] == "assistant"][0]
    assert reloaded_msg["proposals"][0]["status"] == "dismissed"


def test_usage_recording_admin_endpoint_and_quota_enforcement(tmp_path: Path) -> None:
    from app.db import PicksDB

    settings = _make_settings(
        tmp_path,
        dev_bypass_email="admin@example.com",
        member_emails=frozenset({"member@example.com"}),
        member_monthly_token_limit=500,
        app_monthly_token_limit=2000,
        gemini_api_key="test-key",
    )
    app = create_app(settings=settings)
    admin_client = TestClient(app)

    fake_deal = {
        "trail_title": "Nordic Noir",
        "picks": [
            {
                "title": title,
                "creator": "Peter Høeg",
                "translator": "",
                "release_year": 1992,
                "genres": ["Thriller"],
                "subgenre": "Nordic mystery",
                "description": "A glaciologist investigates a boy's death in Copenhagen.",
                "why_it_fits": "Sharp atmospheric procedural.",
                "vibe_tags": ["Wintry", "Taut"],
                "runtime_or_pages": "~450 pp.",
            }
            for title in (
                "Smilla's Sense of Snow",
                "Faceless Killers",
                "Jar City",
                "The Snowman",
            )
        ],
        "pivot_chips": ["Bleaker"],
    }
    usage_payload = {"input_tokens": 300, "output_tokens": 120, "cached_tokens": 0, "total_tokens": 420}

    with patch("app.picks_ai.call_agy_json", return_value=(fake_deal, usage_payload, "gemini-helium-medium")):
        res = admin_client.post(
            "/api/explore/start",
            json={"medium": "book", "genre": "Thriller", "verify_external": False},
        )
        assert res.status_code == 200

    # Admin can view /api/usage and sees recorded tokens
    usage_res = admin_client.get("/api/usage")
    assert usage_res.status_code == 200
    body = usage_res.json()
    assert body["app"]["total_tokens"] == 420
    assert body["app"]["calls"] == 1
    assert body["users"][0]["user_email"] == "admin@example.com"

    # Member is denied /api/usage (403) and capped by member_monthly_token_limit across AI endpoints (429)
    member_settings = _make_settings(
        tmp_path,
        dev_bypass_email="member@example.com",
        member_emails=frozenset({"member@example.com"}),
        member_monthly_token_limit=500,
        app_monthly_token_limit=2000,
        gemini_api_key="test-key",
    )
    member_app = create_app(settings=member_settings)
    member_client = TestClient(member_app)
    assert member_client.get("/api/usage").status_code == 403

    db = PicksDB(member_settings.db_path)
    db.record_usage(
        "member@example.com",
        workflow="explore_start",
        model="gemini-helium",
        usage={"input_tokens": 400, "output_tokens": 200, "total_tokens": 600},
        auth_mode="api_key",
    )
    thr = member_client.post("/api/advisor/threads", json={"medium": "book"}).json()["thread"]

    assert (
        member_client.post(
            "/api/explore/start", json={"medium": "book", "verify_external": False}
        ).status_code
        == 429
    )
    assert (
        member_client.post(
            "/api/explore/refine", json={"trail_id": "trl_any", "verify_external": False}
        ).status_code
        == 429
    )
    assert (
        member_client.post(
            "/api/explore/deep-look", json={"medium": "book", "title": "Dune"}
        ).status_code
        == 429
    )
    assert (
        member_client.post(
            "/api/library/quick-add", json={"medium": "book", "title": "Dune", "verify_external": False}
        ).status_code
        == 429
    )
    assert (
        member_client.post(
            "/api/library/research-preview", data={"medium": "book", "query": "Dune", "verify_external": "false"}
        ).status_code
        == 429
    )
    assert (
        member_client.post(
            f"/api/advisor/threads/{thr['id']}/chat", json={"message": "Hi", "medium": "book"}
        ).status_code
        == 429
    )

    # App-wide monthly cap also enforces 429 on admin
    db.record_usage(
        "admin@example.com",
        workflow="explore_start",
        model="gemini-helium",
        usage={"input_tokens": 1200, "output_tokens": 400, "total_tokens": 1600},
        auth_mode="api_key",
    )
    assert (
        admin_client.post(
            "/api/explore/start", json={"medium": "book", "verify_external": False}
        ).status_code
        == 429
    )


def test_javascript_and_invalid_urls_rejected_and_stripped(tmp_path: Path) -> None:
    from app.db import PicksDB

    settings = _make_settings(tmp_path, dev_bypass_email="admin@example.com")
    client = TestClient(create_app(settings=settings))

    # API rejects javascript: and non-http(s) URLs with 400
    r_bad_cover = client.post(
        "/api/library",
        json={"medium": "book", "title": "Bad Cover", "cover_url": "javascript:alert(1)"},
    )
    assert r_bad_cover.status_code == 400

    r_bad_trailer = client.post(
        "/api/library",
        json={"medium": "movie", "title": "Bad Trailer", "trailer_url": "javascript:alert(2)"},
    )
    assert r_bad_trailer.status_code == 400

    # Valid https URL succeeds, then PATCH with javascript: fails with 400
    ok = client.post(
        "/api/library",
        json={
            "medium": "movie",
            "title": "Good Movie",
            "cover_url": "https://image.tmdb.org/t/p/w342/abc.jpg",
            "trailer_url": "https://www.youtube.com/watch?v=bpXfcTF6iVk",
        },
    )
    assert ok.status_code == 200
    item_id = ok.json()["item"]["id"]

    bad_patch = client.patch(
        f"/api/library/{item_id}",
        json={"trailer_url": "data:text/html,<script>alert(1)</script>"},
    )
    assert bad_patch.status_code == 400

    # CSV import strips javascript: trailer URLs safely instead of storing them
    csv_text = (
        "Name,Director,Release Year,Trailer,Watched\n"
        "Evil Link Film,Someone,2020,javascript:alert(9),false\n"
    )
    imp = client.post("/api/library/import-csv", json={"medium": "movie", "csv_text": csv_text})
    assert imp.status_code == 200
    movies = client.get("/api/library?medium=movie").json()["items"]
    imported = next(m for m in movies if m["title"] == "Evil Link Film")
    assert imported["trailer_url"] == ""

    # DB layer defense-in-depth also strips non-http(s) external_url
    db = PicksDB(settings.db_path)
    db.update_item_sync_state(
        "admin@example.com",
        imported["id"],
        status="synced",
        external_id="ext_1",
        external_url="javascript:evil()",
    )
    fetched = db.get_item("admin@example.com", imported["id"])
    assert fetched is not None
    assert fetched["external_url"] == ""



def test_exports_all_media_and_trails_without_ui_page_limits(tmp_path: Path) -> None:
    import csv
    import io

    from app.db import PicksDB

    owner = "admin@example.com"
    settings = _make_settings(tmp_path, dev_bypass_email=owner)
    client = TestClient(create_app(settings=settings))
    db = PicksDB(settings.db_path)
    with db.connect() as conn:
        conn.executemany(
            """INSERT INTO library_items (id, user_email, medium, title, title_norm, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, '2025-01-01', '2025-01-01')""",
            ((f"{medium}-{n}", owner, medium, f"Title {n}", str(n))
             for medium in ("book", "movie") for n in range(2001)),
        )
    trails = {db.create_trail(owner, medium="book", title=f"Trail {i}")["id"] for i in range(51)}
    db.create_trail("other@example.com", medium="book", title="Other")
    db.upsert_item("other@example.com", medium="book", title="Other")

    data = client.get("/api/export").json()
    assert {t["id"] for t in data["trails"]} == trails
    for medium, field in (("book", "Title"), ("movie", "Name")):
        rows = list(csv.DictReader(io.StringIO(client.get(f"/api/export?format=csv&medium={medium}").text)))
        assert len(data[medium + "s"]) == len(rows) == 2001
        assert {row["id"] for row in data[medium + "s"]} == {f"{medium}-{n}" for n in range(2001)}
        assert [row[field] for row in rows] == [row["title"] for row in data[medium + "s"]]


def test_csv_roundtrip_keeps_status_notes_and_description(tmp_path: Path) -> None:
    from app.csv_io import export_csv_text, import_csv_text
    from app.db import VALID_MEDIA, VALID_STATUSES, PicksDB

    db = PicksDB(tmp_path / "library.db")
    for medium in VALID_MEDIA:
        items = [
            {"title": status, "description": "" if status == "want" else "Short description",
             "notes": "My notes, including\na line break", "status": status}
            for status in VALID_STATUSES
        ]
        result = import_csv_text(db, "example", medium, export_csv_text(items, medium))
        assert result["created"] == len(items)
        actual = {row["title"]: row for row in db.export_items("example", medium)}
        for expected in items:
            assert {key: actual[expected["title"]][key] for key in expected} == expected
