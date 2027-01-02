"""Exploration trails, deduplication, AI routing, and external media verification tests for Picks."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from conftest import make_settings
from fastapi.testclient import TestClient

from app.main import create_app
from app.media_verify import verify_book_open_library, verify_candidate, verify_movie_tmdb


def test_explore_trail_dedupe_and_shelf_toggle(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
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
    trails_before = client.get("/api/trails?medium=book").json()["trails"]
    matched_before = next(t for t in trails_before if t["id"] == trail_id)
    assert matched_before["pick_titles"] == titles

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

    refined_picks = ref.json()["active_step"]["picks"]
    refined_titles = [p["title"] for p in refined_picks]
    trails_after = client.get("/api/trails?medium=book").json()["trails"]
    matched_after = next(t for t in trails_after if t["id"] == trail_id)
    assert matched_after["pick_titles"] == refined_titles
    assert matched_after["total_pick_count"] == len(refined_titles)

    # Adding, consuming, or passing picks removes them from the trail summary's remaining titles
    statuses = ["want", "consumed", "passed"]
    handled_titles: set[str] = set()
    for pick, st in zip(refined_picks, statuses, strict=False):
        client.post(
            "/api/library",
            json={
                "medium": "book",
                "title": pick["title"],
                "creator": pick.get("creator") or "",
                "status": st,
                "rating": "Great" if st == "consumed" else "",
            },
        )
        handled_titles.add(pick["title"])
    trails_filtered = client.get("/api/trails?medium=book").json()["trails"]
    matched_filtered = next(t for t in trails_filtered if t["id"] == trail_id)
    assert matched_filtered["pick_titles"] == [t for t in refined_titles if t not in handled_titles]
    assert matched_filtered["total_pick_count"] == len(refined_titles)

    # Deep look endpoint
    dl = client.post(
        "/api/explore/deep-look",
        json={"medium": "book", "title": "The Gone World", "creator": "Tom Sweterlitsch"},
    )
    assert dl.status_code == 200
    assert dl.json()["deep_look"]["pitch"]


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


def test_admin_uses_agy_subscription_and_member_uses_gemini_api(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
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
    member_settings = replace(
        make_settings(tmp_path / "m", dev_bypass_email="member@example.com"),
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
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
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


def test_explore_step_label_uses_explicit_label_and_clean_truncation(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    # Explicit label (e.g. creator chip) is preserved without chopping the query text
    res = client.post(
        "/api/explore/start",
        json={
            "medium": "movie",
            "query": "Works with the voice or craft of John Carpenter",
            "label": "John Carpenter",
            "verify_external": False,
        },
    )
    assert res.status_code == 200
    assert res.json()["active_step"]["label"] == "John Carpenter"
    assert res.json()["trail"]["seed_query"] == "Works with the voice or craft of John Carpenter"

    # Long freeform query truncates on a word boundary with an ellipsis, never mid-word
    long_q = "Atmospheric 1970s paranoid thrillers with crisp dialogue and bleak wintry cinematography"
    res2 = client.post(
        "/api/explore/start",
        json={"medium": "movie", "query": long_q, "verify_external": False},
    )
    assert res2.status_code == 200
    lbl = res2.json()["active_step"]["label"]
    assert lbl.endswith("…")
    assert len(lbl) <= 56
    assert long_q.startswith(lbl[:-1])
    assert long_q[len(lbl[:-1]) : len(lbl[:-1]) + 1] in ("", " ", ",", ".", ";", ":", "-")


def test_deep_look_program_notes_branch_forks_and_deep_cuts_refiner(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    fake_deep_look = {
        "pitch": "Unfolds almost entirely through overheard Boston conversations.",
        "pacing_and_mood": "Brisk 185-page tempo with quiet winter dread.",
        "taste_alignment": "Matches your preference for sharp dialogue; minimal conventional whodunit plotting.",
        "branch_angles": [
            "Dialogue-only 70s crime",
            "Bleaker winter noir",
            "Blue-collar heist craft",
        ],
    }

    with patch(
        "app.picks_ai.call_agy_json",
        return_value=(
            fake_deep_look,
            {"input_tokens": 220, "output_tokens": 110, "cached_tokens": 0},
            "gemini-4-hydrogen",
        ),
    ) as mock_dl:
        res = client.post(
            "/api/explore/deep-look",
            json={
                "medium": "book",
                "title": "The Friends of Eddie Coyle",
                "creator": "George V. Higgins",
                "release_year": 1970,
                "description": "An aging Boston gunrunner navigates narrow margins.",
            },
        )
    assert res.status_code == 200
    assert mock_dl.call_count == 1
    dl = res.json()["deep_look"]
    assert dl["pitch"] == fake_deep_look["pitch"]
    assert dl["pacing_and_mood"] == fake_deep_look["pacing_and_mood"]
    assert "dialogue" in dl["taste_alignment"]
    assert dl["branch_angles"] == fake_deep_look["branch_angles"]

    # Rejects unsupported medium cleanly
    bad_med = client.post(
        "/api/explore/deep-look",
        json={"medium": "podcast", "title": "Not Supported"},
    )
    assert bad_med.status_code == 400

    # Familiarity ("Deep Cuts") refiner reaches LLM prompt & persists on trail
    seen_prompts: list[str] = []
    fake_deal = {
        "trail_title": "Overlooked 70s Crime",
        "picks": [
            {
                "title": f"Deep Cut {i}",
                "creator": f"Author {i}",
                "translator": "",
                "release_year": 1972 + i,
                "genres": ["Crime"],
                "subgenre": "Regional noir",
                "description": "Premise.",
                "why_it_fits": "Fits.",
                "vibe_tags": ["Spare"],
                "runtime_or_pages": "~200 pp.",
            }
            for i in range(4)
        ],
        "pivot_chips": ["Bleaker", "Shorter", "Heist craft"],
    }

    def _capture_prompt(*_args: Any, **kwargs: Any) -> tuple[dict[str, Any], str]:
        seen_prompts.append(str(kwargs.get("user_prompt") or ""))
        return fake_deal, "gemini-helium-medium"

    with patch("app.picks_ai.call_agy_json", side_effect=_capture_prompt):
        started = client.post(
            "/api/explore/start",
            json={
                "medium": "book",
                "genre": "Crime",
                "refiners": {"familiarity": "Overlooked deep cuts & cult gems"},
                "verify_external": False,
            },
        )
    assert started.status_code == 200
    assert "Discovery tier: Overlooked deep cuts & cult gems" in seen_prompts[0]
    trail_id = started.json()["trail"]["id"]
    root_step_id = started.json()["active_step"]["id"]
    assert started.json()["trail"]["refiners"]["familiarity"] == "Overlooked deep cuts & cult gems"

    # Creating two child steps from the same parent_step_id produces sibling forks in GET /api/trails/{id}
    fork1 = client.post(
        "/api/explore/refine",
        json={
            "trail_id": trail_id,
            "parent_step_id": root_step_id,
            "label": "Dialogue-only 70s crime",
            "steer_prompt": "Dialogue-only 70s crime",
            "verify_external": False,
        },
    )
    fork2 = client.post(
        "/api/explore/refine",
        json={
            "trail_id": trail_id,
            "parent_step_id": root_step_id,
            "label": "Bleaker winter noir",
            "steer_prompt": "Bleaker winter noir",
            "verify_external": False,
        },
    )
    assert fork1.status_code == 200 and fork2.status_code == 200
    fetched = client.get(f"/api/trails/{trail_id}").json()["trail"]
    siblings = [s for s in fetched["steps"] if s["parent_step_id"] == root_step_id]
    assert [s["label"] for s in siblings] == ["Dialogue-only 70s crime", "Bleaker winter noir"]


def test_explore_refine_inherits_saved_trail_refiners_and_merges_overrides(tmp_path: Path) -> None:
    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    fake_deal = {
        "trail_title": "Classic Deep Cuts",
        "picks": [
            {
                "title": f"Classic Cut {i}",
                "creator": f"Author {i}",
                "translator": "",
                "release_year": 1974 + i,
                "genres": ["Crime"],
                "subgenre": "Regional noir",
                "description": "Premise.",
                "why_it_fits": "Fits.",
                "vibe_tags": ["Spare"],
                "runtime_or_pages": "~210 pp.",
            }
            for i in range(4)
        ],
        "pivot_chips": ["Bleaker", "Shorter", "Witty"],
    }
    seen_prompts: list[str] = []

    def _capture_prompt(*_args: Any, **kwargs: Any) -> tuple[dict[str, Any], str]:
        seen_prompts.append(str(kwargs.get("user_prompt") or ""))
        return fake_deal, "gemini-helium-medium"

    with patch("app.picks_ai.call_agy_json", side_effect=_capture_prompt):
        started = client.post(
            "/api/explore/start",
            json={
                "medium": "book",
                "genre": "Crime",
                "refiners": {
                    "era": "Classic (pre-1990)",
                    "familiarity": "Overlooked deep cuts & cult gems",
                },
                "verify_external": False,
            },
        )
        assert started.status_code == 200
        trail_id = started.json()["trail"]["id"]
        step_id = started.json()["active_step"]["id"]

        # Reroll without refiners inherits both saved trail refiners
        reroll = client.post(
            "/api/explore/refine",
            json={
                "trail_id": trail_id,
                "parent_step_id": step_id,
                "reroll": True,
                "verify_external": False,
            },
        )
        assert reroll.status_code == 200
        assert "Era: Classic (pre-1990)" in seen_prompts[-1]
        assert "Discovery tier: Overlooked deep cuts & cult gems" in seen_prompts[-1]

        # Explicit partial override adds mood without clobbering era or familiarity
        override = client.post(
            "/api/explore/refine",
            json={
                "trail_id": trail_id,
                "parent_step_id": step_id,
                "steer_prompt": "Drier humor",
                "refiners": {"mood": "Witty & dryly funny"},
                "verify_external": False,
            },
        )
        assert override.status_code == 200
        assert "Era: Classic (pre-1990)" in seen_prompts[-1]
        assert "Discovery tier: Overlooked deep cuts & cult gems" in seen_prompts[-1]
        assert "Mood: Witty & dryly funny" in seen_prompts[-1]


def test_verify_candidate_tmdb_fallback_and_no_synthetic_trailer_url(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path, tmdb_api_key="tmdb-key", youtube_api_key="yt-key")

    # 1. verify_external=False never injects synthetic YouTube search URL
    no_ext = verify_candidate(cfg, "movie", {"title": "Thief", "release_year": 1981}, verify_external=False)
    assert no_ext["trailer_url"] == ""

    # 2. TMDB misses -> falls back to Wikipedia (poster + overview) + YouTube Data API (watch?v=)
    tmdb_miss = MagicMock(status_code=200)
    tmdb_miss.json.return_value = {"results": []}
    wiki_hit = MagicMock(status_code=200)
    wiki_hit.json.return_value = {
        "query": {
            "pages": {
                "1": {
                    "index": 1,
                    "fullurl": "https://en.wikipedia.org/wiki/Obscure_Film",
                    "thumbnail": {"source": "https://upload.wikimedia.org/thumb.jpg"},
                    "extract": "An atmospheric 1978 thriller.",
                }
            }
        }
    }
    yt_hit = MagicMock(status_code=200)
    yt_hit.json.return_value = {"items": [{"id": {"videoId": "ytFallback123"}}]}

    with patch("app.media_verify.requests.get", side_effect=[tmdb_miss, tmdb_miss, wiki_hit, yt_hit]):
        res = verify_candidate(
            cfg,
            "movie",
            {"title": "Obscure Film", "release_year": 1978},
            verify_external=True,
            include_overview=True,
        )
    assert res["verified"] is True
    assert res["cover_url"] == "https://upload.wikimedia.org/thumb.jpg"
    assert res["description"] == "An atmospheric 1978 thriller."
    assert res["trailer_url"] == "https://www.youtube.com/watch?v=ytFallback123"

    # 3. TMDB hits with poster/overview but NO YouTube video -> falls back to YouTube Data API
    tmdb_search = MagicMock(status_code=200)
    tmdb_search.json.return_value = {"results": [{"id": 55, "title": "Cure", "release_date": "1997-12-27"}]}
    tmdb_detail_no_vid = MagicMock(status_code=200)
    tmdb_detail_no_vid.json.return_value = {
        "id": 55,
        "title": "Cure",
        "release_date": "1997-12-27",
        "runtime": 111,
        "poster_path": "/cure.jpg",
        "overview": "A Tokyo detective investigates a string of strange murders.",
        "credits": {"crew": [{"job": "Director", "name": "Kiyoshi Kurosawa"}]},
        "videos": {"results": []},
    }
    yt_hit2 = MagicMock(status_code=200)
    yt_hit2.json.return_value = {"items": [{"id": {"videoId": "cureTrailer97"}}]}
    with patch("app.media_verify.requests.get", side_effect=[tmdb_search, tmdb_detail_no_vid, yt_hit2]):
        res2 = verify_candidate(
            cfg,
            "movie",
            {"title": "Cure", "release_year": 1997},
            verify_external=True,
            include_overview=True,
        )
    assert res2["verified"] is True
    assert res2["cover_url"].endswith("/cure.jpg")
    assert res2["trailer_url"] == "https://www.youtube.com/watch?v=cureTrailer97"

    # 4. Neither TMDB nor YouTube has a trailer -> trailer_url stays "" (never synthetic search URL)
    cfg_no_yt = make_settings(tmp_path / "noyt", tmdb_api_key="tmdb-key", youtube_api_key="")
    with patch("app.media_verify.requests.get", side_effect=[tmdb_search, tmdb_detail_no_vid]):
        res3 = verify_candidate(
            cfg_no_yt,
            "movie",
            {"title": "Cure", "release_year": 1997},
            verify_external=True,
        )
    assert res3["verified"] is True
    assert res3["trailer_url"] == ""


def test_quick_add_wikipedia_metadata_key_aliases_and_clean_truncation(tmp_path: Path) -> None:
    from app.media_verify import truncate_clean

    # 1. Word-boundary & sentence-boundary truncation never cuts mid-word
    long_single_sentence = ("A journalist tracks a killer across Northern California " * 11) + "taunting police with letters and ciphers"
    clipped = truncate_clean(long_single_sentence, max_len=615)
    assert len(clipped) <= 615
    assert not clipped.endswith("with le")
    assert clipped.endswith("…")

    multi_sentence = (
        "Zodiac is a 2007 American mystery thriller film directed by David Fincher. "
        "It follows reporters and detectives obsessed with the Zodiac Killer who taunts police with letters and ciphers. "
        + ("Extra trailing detail about the production and theatrical release " * 10)
    )
    sent_clipped = truncate_clean(multi_sentence, max_len=600)
    assert sent_clipped.endswith("letters and ciphers.")
    assert "Extra trailing" not in sent_clipped

    # 2. Zero-key quick-add (fallback mode) parses Wikipedia director, year, genres, subgenre & clean overview
    app = create_app(
        settings=make_settings(
            tmp_path,
            dev_bypass_email="member@example.com",
            member_emails=frozenset({"member@example.com"}),
            gemini_api_key="",
        )
    )
    client = TestClient(app)

    wiki_resp = MagicMock(status_code=200)
    wiki_resp.json.return_value = {
        "query": {
            "pages": {
                "1": {
                    "index": 1,
                    "title": "Zodiac (film)",
                    "fullurl": "https://en.wikipedia.org/wiki/Zodiac_(film)",
                    "thumbnail": {"source": "https://upload.wikimedia.org/zodiac.jpg"},
                    "extract": (
                        "Zodiac is a 2007 American mystery thriller film directed by David Fincher "
                        "from a screenplay by James Vanderbilt, based on the 1986 non-fiction book by Robert Graysmith. "
                        "The film tells the story of the manhunt for the Zodiac Killer, a serial killer who terrorized "
                        "the San Francisco Bay Area during the late 1960s and early 1970s, taunting police with letters "
                        "and ciphers mailed to newspapers."
                    ),
                }
            }
        }
    }
    with patch("app.media_verify.requests.get", return_value=wiki_resp):
        res = client.post(
            "/api/library/quick-add",
            data={"medium": "movie", "query": "zodiac", "status": "want", "verify_external": "true"},
        )
    assert res.status_code == 200
    item = res.json()["item"]
    assert item["title"] == "Zodiac"
    assert item["creator"] == "David Fincher"
    assert item["release_year"] == 2007
    assert "Thriller" in item["genres"]
    assert item["subgenre"] == "Mystery thriller"
    assert item["description"].endswith("mailed to newspapers.")

    # 3. Alternate LLM key names (director/year/genre/summary) still map cleanly to saved item fields
    alias_app = create_app(
        settings=make_settings(
            tmp_path / "alias",
            dev_bypass_email="admin@example.com",
            gemini_api_key="test-key",
            admin_auth_mode="api_key",
        )
    )
    alias_client = TestClient(alias_app)
    with patch(
        "app.picks_ai.extract_structured_json",
        return_value={
            "medium": "movie",
            "title": "Memories of Murder",
            "director": "Bong Joon-ho",
            "year": "2003",
            "genre": "Drama, Thriller",
            "sub_genre": "Rural Korean procedural",
            "summary": "Two provincial detectives investigate a series of baffling murders in 1986 South Korea.",
        },
    ):
        res_alias = alias_client.post(
            "/api/library/quick-add",
            data={"medium": "movie", "query": "Memories of Murder", "verify_external": "false"},
        )
    assert res_alias.status_code == 200
    alias_item = res_alias.json()["item"]
    assert alias_item["creator"] == "Bong Joon-ho"
    assert alias_item["release_year"] == 2003
    assert alias_item["genres"] == ["Drama", "Thriller"]
    assert alias_item["subgenre"] == "Rural Korean procedural"
    assert "provincial detectives" in alias_item["description"]


def test_explore_under_2h_refiner_filters_long_movies_and_deep_look_dedupes_synopsis(tmp_path: Path) -> None:
    from app.db import parse_length_refiner_limit

    assert parse_length_refiner_limit("Under 2h", "movie") == 120
    assert parse_length_refiner_limit("Under 1h 50m", "movie") == 110
    assert parse_length_refiner_limit("Short & tight", "movie") == 120
    assert parse_length_refiner_limit("Short & tight", "book") == 250
    assert parse_length_refiner_limit("Under 250 pp.", "book") == 250

    app = create_app(settings=make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    # Mocked LLM returns Burning (2h 28m) alongside 4 movies under 2h -> Burning is filtered out!
    fake_deal = {
        "trail_title": "Nocturnal Thrillers",
        "picks": [
            {
                "title": "Burning",
                "creator": "Lee Chang-dong",
                "translator": "",
                "release_year": 2018,
                "genres": ["Drama", "Thriller"],
                "subgenre": "Slow-burn Korean mystery",
                "description": "An aspiring writer grows uneasy around a wealthy stranger.",
                "why_it_fits": "Twilight atmosphere.",
                "vibe_tags": ["Slow Burn"],
                "runtime_or_pages": "2h 28m",
            },
            *[
                {
                    "title": t,
                    "creator": "Director",
                    "translator": "",
                    "release_year": 1995,
                    "genres": ["Thriller"],
                    "subgenre": "Nocturnal noir",
                    "description": "Premise.",
                    "why_it_fits": "Fits.",
                    "vibe_tags": ["Taut"],
                    "runtime_or_pages": rt,
                }
                for t, rt in (
                    ("Le Samouraï", "1h 45m"),
                    ("Blood Simple", "1h 39m"),
                    ("Deep Cover", "1h 47m"),
                    ("The Limey", "1h 29m"),
                )
            ],
        ],
        "pivot_chips": ["Darker", "1970s"],
    }
    with patch("app.picks_ai.call_agy_json", return_value=(fake_deal, "gemini-helium-medium")):
        res = client.post(
            "/api/explore/start",
            json={
                "medium": "movie",
                "genre": "Thriller",
                "refiners": {"length": "Under 2h"},
                "verify_external": False,
            },
        )
    assert res.status_code == 200
    titles = [p["title"] for p in res.json()["active_step"]["picks"]]
    assert "Burning" not in titles
    assert titles == ["Le Samouraï", "Blood Simple", "Deep Cover", "The Limey"]

    # Offline fallback also enforces Under 2h (excludes Memories of Murder 2h 11m & Thief 2h 03m)
    fb_res = client.post(
        "/api/explore/start",
        json={
            "medium": "movie",
            "genre": "Thriller",
            "refiners": {"length": "Under 2h"},
            "verify_external": False,
        },
    )
    assert fb_res.status_code == 200
    fb_titles = [p["title"] for p in fb_res.json()["active_step"]["picks"]]
    assert "Memories of Murder" not in fb_titles
    assert "Thief" not in fb_titles
    assert len(fb_titles) == 4

    # Deep-look fallback never echoes card synopsis verbatim in pitch
    synopsis = "A secretive audio expert suspects the couple he recorded are in danger."
    dl = client.post(
        "/api/explore/deep-look",
        json={
            "medium": "movie",
            "title": "The Conversation",
            "creator": "Francis Ford Coppola",
            "description": synopsis,
        },
    )
    assert dl.status_code == 200
    assert dl.json()["deep_look"]["pitch"] != synopsis
