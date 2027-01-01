"""Library CRUD, quick-add, URL sanitization, CSV & JSON export tests for Picks."""

from __future__ import annotations

import base64
import csv
import io
from pathlib import Path
from unittest.mock import patch

from conftest import make_settings
from fastapi.testclient import TestClient

from app.csv_io import export_csv_text, import_csv_text
from app.db import VALID_MEDIA, VALID_STATUSES, PicksDB, parse_length_value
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

    # Legacy PUT /api/taste/notes removed in favor of unified PATCH /api/suite/app-settings
    assert (
        client.put(
            "/api/taste/notes",
            json={"medium": "book", "notes": "Legacy endpoint"},
        ).status_code
        == 404
    )
    notes_res = client.patch(
        "/api/suite/app-settings",
        json={"values": {"book_taste_notes": "Love tight procedural dialogue."}},
    )
    assert notes_res.status_code == 200
    assert "procedural" in notes_res.json()["values"]["book_taste_notes"]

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
    assert saved_movie["trailer_url"] == ""
    assert client.get("/api/library?medium=movie&status=want").json()["total"] == 1

    # Unsupported file type surfaces ExtractionError status_code (400) cleanly
    bad_file = client.post(
        "/api/library/quick-add",
        data={"medium": "auto", "verify_external": "false"},
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_file.status_code == 400

    # Dead /api/library/research-preview route is removed
    assert "/api/library/research-preview" not in {getattr(r, "path", "") for r in app.routes}
    assert (
        client.post(
            "/api/library/research-preview",
            data={"medium": "auto", "query": "Piranesi"},
        ).status_code
        in {404, 405}
    )


def test_synthetic_youtube_search_urls_never_persisted_and_legacy_rows_re_enriched(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, dev_bypass_email="admin@example.com")
    app = create_app(settings=settings)
    client = TestClient(app)

    synthetic_url = "https://www.youtube.com/results?search_query=Thief+1981+official+trailer"

    # POST /api/library and PATCH /api/library/{id} never persist synthetic search URLs
    created = client.post(
        "/api/library",
        json={
            "medium": "movie",
            "title": "Thief",
            "creator": "Michael Mann",
            "release_year": 1981,
            "trailer_url": synthetic_url,
            "status": "want",
        },
    )
    assert created.status_code == 200
    item_id = created.json()["item"]["id"]
    assert created.json()["item"]["trailer_url"] == ""

    patched = client.patch(f"/api/library/{item_id}", json={"trailer_url": synthetic_url})
    assert patched.status_code == 200
    assert patched.json()["item"]["trailer_url"] == ""

    # CSV import also strips synthetic search URLs while preserving real watch URLs
    csv_text = (
        "Name,Director,Release Year,Trailer,Watched\n"
        f"Search URL Film,Someone,2021,{synthetic_url},false\n"
        "Real Trailer Film,Someone,2022,https://www.youtube.com/watch?v=real123,false\n"
    )
    imp = client.post("/api/library/import-csv", json={"medium": "movie", "csv_text": csv_text})
    assert imp.status_code == 200
    by_title = {i["title"]: i for i in client.get("/api/library?medium=movie").json()["items"]}
    assert by_title["Search URL Film"]["trailer_url"] == ""
    assert by_title["Real Trailer Film"]["trailer_url"] == "https://www.youtube.com/watch?v=real123"

    # Legacy SQLite row with a persisted synthetic trailer URL is treated as empty by /enrich
    db = PicksDB(settings.db_path)
    legacy, _ = db.upsert_item(
        "admin@example.com",
        medium="movie",
        title="Legacy Movie",
        creator="Director",
        release_year=2019,
        cover_url="https://image.tmdb.org/t/p/w342/legacy.jpg",
        description="Complete description.",
        runtime_or_pages="1h 50m",
        trailer_url=synthetic_url,
        status="want",
    )
    assert legacy["trailer_url"] == synthetic_url

    # When verify_candidate still returns no real trailer (or a synthetic URL), enrich does NOT persist it
    with patch("app.routes.library.verify_candidate", return_value={"trailer_url": synthetic_url}) as mock_v1:
        res_empty = client.post(f"/api/library/{legacy['id']}/enrich")
        assert res_empty.status_code == 200
        assert res_empty.json()["enriched"] is False
        assert mock_v1.call_count == 1

    # When TMDB/YouTube later resolves a real watch?v= URL, enrich replaces the legacy synthetic URL
    real_watch = "https://www.youtube.com/watch?v=official999"
    with patch("app.routes.library.verify_candidate", return_value={"trailer_url": real_watch}) as mock_v2:
        res_real = client.post(f"/api/library/{legacy['id']}/enrich")
        assert res_real.status_code == 200
        assert res_real.json()["enriched"] is True
        assert res_real.json()["item"]["trailer_url"] == real_watch
        assert mock_v2.call_count == 1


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


def test_parse_length_value_books_and_movies() -> None:
    assert parse_length_value("185 pp.", "book") == 185
    assert parse_length_value("~320 pp.", "book") == 320
    assert parse_length_value("245 pages", "book") == 245
    assert parse_length_value("1,024 p.", "book") == 1024
    assert parse_length_value("220", "book") == 220
    assert parse_length_value("", "book") is None
    assert parse_length_value("unknown", "book") is None

    assert parse_length_value("2h 03m", "movie") == 123
    assert parse_length_value("1h 44m", "movie") == 104
    assert parse_length_value("2h", "movie") == 120
    assert parse_length_value("95 min", "movie") == 95
    assert parse_length_value("81m", "movie") == 81
    assert parse_length_value("105", "movie") == 105
    assert parse_length_value("", "movie") is None
    assert parse_length_value("TBD", "movie") is None


def test_nightstand_stack_caps_progress_reorder_and_finish_clears_slot(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    book_ids: list[str] = []
    for title in ("Eddie Coyle", "Piranesi", "The Hot Rock", "Rogue Male"):
        r = client.post(
            "/api/library",
            json={"medium": "book", "title": title, "status": "want", "runtime_or_pages": "210 pp."},
        )
        assert r.status_code == 200
        book_ids.append(r.json()["item"]["id"])

    # Pin 3 books cleanly (book cap = 3)
    for rank, bid in enumerate(book_ids[:3], start=1):
        p = client.patch(f"/api/library/{bid}", json={"stack_rank": rank})
        assert p.status_code == 200
        assert p.json()["item"]["stack_rank"] == rank
        assert p.json()["item"]["in_progress"] is False

    # 4th book hits book cap with 409 Conflict
    over = client.patch(f"/api/library/{book_ids[3]}", json={"stack_rank": 4})
    assert over.status_code == 409
    assert "3/3" in over.json()["detail"]

    # Reordering an already-pinned item works even when stack is full
    reord = client.patch(f"/api/library/{book_ids[2]}", json={"stack_rank": 1})
    assert reord.status_code == 200
    assert reord.json()["item"]["stack_rank"] == 1

    # Start / pause in_progress
    start_res = client.patch(f"/api/library/{book_ids[0]}", json={"in_progress": True})
    assert start_res.status_code == 200
    assert start_res.json()["item"]["in_progress"] is True

    # GET /api/library returns stack_cap=3 and complete stack_items even when search filters backlog
    lib_filtered = client.get("/api/library?medium=book&status=want&search=Rogue")
    assert lib_filtered.status_code == 200
    body = lib_filtered.json()
    assert body["stack_cap"] == 3
    assert len(body["stack_items"]) == 3
    assert [it["title"] for it in body["items"]] == ["Rogue Male"]

    # Shelving clears stack_rank & in_progress and frees a slot
    shelve = client.patch(f"/api/library/{book_ids[0]}", json={"stack_rank": None})
    assert shelve.status_code == 200
    assert shelve.json()["item"]["stack_rank"] is None
    assert shelve.json()["item"]["in_progress"] is False

    # Now 4th book can pin (and auto-pin via in_progress=True also works)
    pin4 = client.patch(f"/api/library/{book_ids[3]}", json={"in_progress": True})
    assert pin4.status_code == 200
    assert pin4.json()["item"]["stack_rank"] is not None
    assert pin4.json()["item"]["in_progress"] is True

    # Finishing a pinned item (inline Finish & Rate) clears stack_rank & in_progress automatically
    finish = client.patch(
        f"/api/library/{book_ids[3]}",
        json={"status": "consumed", "rating": "Great", "notes": "Taut chase thriller"},
    )
    assert finish.status_code == 200
    fin_item = finish.json()["item"]
    assert fin_item["status"] == "consumed"
    assert fin_item["rating"] == "Great"
    assert fin_item["notes"] == "Taut chase thriller"
    assert fin_item["stack_rank"] is None
    assert fin_item["in_progress"] is False
    assert fin_item["consumed_at"] != ""

    # Cannot pin or mark in_progress on a consumed item
    assert client.patch(f"/api/library/{book_ids[3]}", json={"stack_rank": 1}).status_code == 400
    assert client.patch(f"/api/library/{book_ids[3]}", json={"in_progress": True}).status_code == 400
    # Invalid stack_rank values rejected
    assert client.patch(f"/api/library/{book_ids[0]}", json={"stack_rank": 0}).status_code == 400
    assert client.patch(f"/api/library/{book_ids[0]}", json={"stack_rank": -2}).status_code == 400
    assert (
        client.patch(f"/api/library/{book_ids[0]}", json={"stack_rank": None, "in_progress": True}).status_code
        == 400
    )

    # Undo restoring a finished item back to want restores stack_rank & clears consumed_at
    undo = client.patch(
        f"/api/library/{book_ids[3]}",
        json={"status": "want", "rating": "", "notes": "", "stack_rank": 3, "in_progress": True},
    )
    assert undo.status_code == 200
    undone = undo.json()["item"]
    assert undone["status"] == "want"
    assert undone["stack_rank"] == 3
    assert undone["in_progress"] is True
    assert undone["consumed_at"] == ""

    # Movies have an independent cap of 5
    movie_ids: list[str] = []
    for i in range(6):
        rm = client.post(
            "/api/library",
            json={"medium": "movie", "title": f"Film {i}", "status": "want", "runtime_or_pages": "1h 45m"},
        )
        assert rm.status_code == 200
        movie_ids.append(rm.json()["item"]["id"])

    for rank, mid in enumerate(movie_ids[:5], start=1):
        pm = client.patch(f"/api/library/{mid}", json={"stack_rank": rank})
        assert pm.status_code == 200

    over_movie = client.patch(f"/api/library/{movie_ids[5]}", json={"stack_rank": 6})
    assert over_movie.status_code == 409
    assert "5/5" in over_movie.json()["detail"]

    mov_list = client.get("/api/library?medium=movie&status=want").json()
    assert mov_list["stack_cap"] == 5
    assert len(mov_list["stack_items"]) == 5


def test_library_sort_param_recent_shortest_year_title(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, dev_bypass_email="admin@example.com")
    client = TestClient(create_app(settings=settings))
    db = PicksDB(settings.db_path)

    books = [
        ("Zebra Tales", 1995, "~320 pp.", "2026-01-01T00:00:00Z"),
        ("Alpha Short", 1970, "116 pp.", "2026-01-03T00:00:00Z"),
        ("Middle Unknown", None, "", "2026-01-04T00:00:00Z"),
        ("Beta Classic", 1959, "245 pages", "2026-01-02T00:00:00Z"),
    ]
    for title, yr, length, created_at in books:
        item, _ = db.upsert_item(
            "admin@example.com",
            medium="book",
            title=title,
            release_year=yr,
            runtime_or_pages=length,
            status="want",
        )
        with db.connect() as conn:
            conn.execute("UPDATE library_items SET created_at = ? WHERE id = ?", (created_at, item["id"]))

    by_recent = [x["title"] for x in client.get("/api/library?medium=book&status=want&sort=recent").json()["items"]]
    assert by_recent == ["Middle Unknown", "Alpha Short", "Beta Classic", "Zebra Tales"]

    by_shortest = [
        x["title"] for x in client.get("/api/library?medium=book&status=want&sort=shortest").json()["items"]
    ]
    assert by_shortest == ["Alpha Short", "Beta Classic", "Zebra Tales", "Middle Unknown"]

    by_year = [x["title"] for x in client.get("/api/library?medium=book&status=want&sort=year").json()["items"]]
    assert by_year == ["Beta Classic", "Alpha Short", "Zebra Tales", "Middle Unknown"]

    by_title = [x["title"] for x in client.get("/api/library?medium=book&status=want&sort=title").json()["items"]]
    assert by_title == ["Alpha Short", "Beta Classic", "Middle Unknown", "Zebra Tales"]

    # Movie shortest sort handles mixed "2h 03m", "95 min", "1h 21m", and missing runtime
    for title, rt in [
        ("Thief", "2h 03m"),
        ("Run Lola Run", "1h 21m"),
        ("Green Room", "95 min"),
        ("No Runtime Film", ""),
    ]:
        client.post(
            "/api/library",
            json={"medium": "movie", "title": title, "status": "want", "runtime_or_pages": rt},
        )
    movies_short = [
        x["title"] for x in client.get("/api/library?medium=movie&status=want&sort=shortest").json()["items"]
    ]
    assert movies_short == ["Run Lola Run", "Green Room", "Thief", "No Runtime Film"]


def test_stack_isolation_and_upsert_restore_snapshot(tmp_path: Path) -> None:
    db = PicksDB(tmp_path / "stack_iso.db")
    alice, bob = "alice@example.com", "bob@example.com"

    alice_items = [
        db.upsert_item(alice, medium="book", title=f"Alice {i}", status="want")[0] for i in range(4)
    ]
    for rank, it in enumerate(alice_items[:3], start=1):
        db.patch_item(alice, it["id"], {"stack_rank": rank, "in_progress": rank == 1})

    # Bob's stack is unaffected by Alice being at cap
    bob_item, _ = db.upsert_item(bob, medium="book", title="Bob 1", status="want")
    bob_pinned = db.patch_item(bob, bob_item["id"], {"stack_rank": 1})
    assert bob_pinned is not None and bob_pinned["stack_rank"] == 1

    # Marking Alice's pinned book consumed via upsert_item clears stack_rank & in_progress
    snap = db.get_item(alice, alice_items[0]["id"])
    assert snap is not None and snap["stack_rank"] == 1 and snap["in_progress"] is True
    consumed, _ = db.upsert_item(alice, medium="book", title="Alice 0", status="consumed", rating="Great")
    assert consumed["stack_rank"] is None and consumed["in_progress"] is False

    # Restoring snapshot brings stack_rank & in_progress back when a slot is open
    restored = db.restore_item_snapshot(alice, alice_items[0]["id"], snap)
    assert restored is not None and restored["stack_rank"] == 1 and restored["in_progress"] is True

    # If the slot gets filled before snapshot restore, restore safely falls back to unpinned instead of crashing
    db.upsert_item(alice, medium="book", title="Alice 0", status="consumed", rating="Good")
    db.patch_item(alice, alice_items[3]["id"], {"stack_rank": 4})
    restored_unpinned = db.restore_item_snapshot(alice, alice_items[0]["id"], snap)
    assert restored_unpinned is not None
    assert restored_unpinned["status"] == "want"
    assert restored_unpinned["stack_rank"] is None
    assert restored_unpinned["in_progress"] is False
