"""Library CRUD, quick-add/research-preview, URL sanitization, CSV & JSON export tests for Picks."""

from __future__ import annotations

import base64
import csv
import io
from pathlib import Path
from unittest.mock import patch

from conftest import make_settings
from fastapi.testclient import TestClient

from app.csv_io import export_csv_text, import_csv_text
from app.db import VALID_MEDIA, VALID_STATUSES, PicksDB
from app.main import create_app


def test_library_crud_csv_and_taste_summary(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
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


def test_library_per_status_genre_counts(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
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
        settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"),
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
    app = create_app(
        settings=make_settings(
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
    app = create_app(
        settings=make_settings(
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


def test_javascript_and_invalid_urls_rejected_and_stripped(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, dev_bypass_email="admin@example.com")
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
    owner = "admin@example.com"
    settings = make_settings(tmp_path, dev_bypass_email=owner)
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
    db = PicksDB(tmp_path / "library.db")
    for medium in VALID_MEDIA:
        items = [
            {
                "title": status,
                "description": "" if status == "want" else "Short description",
                "notes": "My notes, including\na line break",
                "status": status,
            }
            for status in VALID_STATUSES
        ]
        result = import_csv_text(db, "example", medium, export_csv_text(items, medium))
        assert result["created"] == len(items)
        actual = {row["title"]: row for row in db.export_items("example", medium)}
        for expected in items:
            assert {key: actual[expected["title"]][key] for key in expected} == expected


def test_enrich_library_item_fills_missing_fields_without_overwriting(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    created = client.post(
        "/api/library",
        json={
            "medium": "movie",
            "title": "Possessor",
            "status": "want",
            "notes": "Keep my personal note",
        },
    ).json()["item"]
    orig_updated_at = created["updated_at"]

    mocked = {
        "cover_url": "https://image.tmdb.org/t/p/w342/possessor.jpg",
        "description": "An agent works for a secretive organization using brain-implant technology.",
        "trailer_url": "https://www.youtube.com/watch?v=abc123",
        "runtime_or_pages": "1h 43m",
        "creator": "Brandon Cronenberg",
        "release_year": 2020,
    }
    with patch("app.routes.library.verify_candidate", return_value=mocked) as mock_verify:
        res = client.post(f"/api/library/{created['id']}/enrich")
        assert res.status_code == 200
        body = res.json()
        assert body["enriched"] is True
        item = body["item"]
        assert item["cover_url"] == mocked["cover_url"]
        assert item["description"] == mocked["description"]
        assert item["trailer_url"] == mocked["trailer_url"]
        assert item["runtime_or_pages"] == "1h 43m"
        assert item["creator"] == "Brandon Cronenberg"
        assert item["release_year"] == 2020
        assert item["notes"] == "Keep my personal note"
        assert item["updated_at"] == orig_updated_at
        assert mock_verify.call_count == 1

        # Second call sees all fields populated and skips external lookup
        res2 = client.post(f"/api/library/{created['id']}/enrich")
        assert res2.status_code == 200
        assert res2.json()["enriched"] is False
        assert mock_verify.call_count == 1
