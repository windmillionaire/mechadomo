"""Speaking accent evaluation, cached TTS, recording security, and YouTube immersion workflow tests."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.audio_coach import GeminiAudioCoach, GeminiTTSClient
from tests.conftest import make_settings, signed_in_client


def test_two_pass_neon_and_fast_helium_accent_evaluation_and_trouble_log(tmp_path: Path) -> None:
    client, coach, tts = signed_in_client(tmp_path)
    card = client.get("/api/review/queue").json()["cards"][0]

    # Test iOS audio/mp4 upload in Neon 2-Pass mode
    res = client.post(
        "/api/speak/evaluate",
        files={"audio": ("speech.m4a", b"fake-mp4-audio-bytes", "audio/mp4")},
        data={"card_id": card["id"], "target_text": card["back"], "duration_sec": "3.4"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["attempt"]["intelligibility"] == "understood_with_accent"
    assert body["passes"] == 2
    assert body["audio_url"].startswith("/api/speak/recording/")
    assert client.get(body["audio_url"]).status_code == 200

    # Trouble spot logged automatically
    drills = client.get("/api/speak/drills").json()
    assert any(ts["tag"] == "single_tap_r" for ts in drills["trouble_spots"])

    # Switch preference to Fast Helium mode
    pref = client.patch("/api/preferences", json={"accent_mode": "fast"}).json()
    assert pref["accent_mode"] == "fast"
    res_fast = client.post(
        "/api/speak/evaluate",
        files={"audio": ("speech.webm", b"fake-webm-bytes", "audio/webm;codecs=opus")},
        data={"target_text": card["back"], "duration_sec": "2.1"},
    )
    assert res_fast.status_code == 200
    assert res_fast.json()["attempt"]["eval_mode"] == "fast"
    assert len(coach.calls) == 2

    # Cached TTS hits disk on second fetch
    t1 = client.get(f"/api/tts/card/{card['id']}?speed=normal")
    assert t1.status_code == 200
    assert t1.headers.get("x-tts-cached") == "0"
    t2 = client.get(f"/api/tts/card/{card['id']}?speed=normal")
    assert t2.status_code == 200
    assert t2.headers.get("x-tts-cached") == "1"
    assert tts.synth_count == 1


def test_youtube_curate_paste_analyze_and_mine_to_flashcards(tmp_path: Path) -> None:
    client, _, _ = signed_in_client(tmp_path, youtube_api_key="yt-key-123")

    cur = client.post("/api/videos/curate", json={"query": "Barcelona tapas", "topic_tag": "Food"}).json()
    assert cur["added_count"] == 1
    vid_id = cur["videos"][0]["id"]

    analyzed = client.post(f"/api/videos/{vid_id}/analyze").json()["video"]
    assert analyzed["breakdown"]["dialect_tag"] == "Spain (Barcelona)"
    kp = analyzed["breakdown"]["key_phrases"][0]

    mined = client.post(
        f"/api/videos/{vid_id}/mine",
        json={
            "phrase": kp["phrase"],
            "meaning": kp["meaning"],
            "note": kp["note"],
            "card_type": "speak",
            "start_sec": kp["start_sec"],
            "end_sec": kp["end_sec"],
        },
    ).json()
    assert mined["card"]["deck"] == "YouTube Immersion"
    assert mined["card"]["source"] == "youtube"

    # Paste URL works too
    pasted = client.post("/api/videos/add", json={"url": "https://youtu.be/abcDEF12345"}).json()
    assert pasted["video"]["youtube_id"] == "abcDEF12345"


def test_recording_path_traversal_and_audio_coach_thread_safety(tmp_path: Path) -> None:
    client, _, _ = signed_in_client(tmp_path)
    # Path traversal attempts on recording endpoint are rejected
    assert client.get("/api/speak/recording/..%2Fsecret.wav").status_code in {400, 404}
    assert client.get("/api/speak/recording/foo..bar.wav").status_code == 400

    # Thread-local sessions in GeminiAudioCoach and GeminiTTSClient yield distinct Session objects per thread
    settings = make_settings(tmp_path)
    coach = GeminiAudioCoach(settings)
    tts = GeminiTTSClient(settings)
    barrier = threading.Barrier(2, timeout=5)

    def _worker():
        coach_session, tts_session = coach._get_session(), tts._get_session()
        barrier.wait()
        assert coach_session is coach._get_session()
        assert tts_session is tts._get_session()
        return coach_session, tts_session

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(_worker) for _ in range(2)]
        first, second = (worker.result() for worker in workers)
    assert first[0] is not second[0]
    assert first[1] is not second[1]


def test_dual_track_ambiguous_spans_30_day_audio_expiry_and_drill_delete(tmp_path: Path) -> None:
    """Pass-1 ambiguous_spans persist, 30-day expired recordings degrade cleanly, and DELETE drill works."""
    import os
    import time

    client, _, _ = signed_in_client(tmp_path)
    drills_data = client.get("/api/speak/drills").json()
    drill = drills_data["drills"][0]

    # 1. Record Take 1 on the drill -> persists Pass-1 ambiguous_spans & first_listen_clarity
    r1 = client.post(
        "/api/speak/evaluate",
        files={"audio": ("take1.m4a", b"take-1-audio-bytes", "audio/mp4")},
        data={
            "drill_id": drill["id"],
            "target_text": drill["target_phrase"],
            "duration_sec": "4.2",
        },
    )
    assert r1.status_code == 200
    att1 = r1.json()["attempt"]
    assert att1["ambiguous_spans"] == ["pala llevar"]
    assert att1["first_listen_clarity"] == "minor_effort"
    assert att1["audio_available"] is True
    assert att1["audio_expired"] is False
    assert att1["audio_url"] == f"/api/speak/recording/{att1['audio_filename']}"
    assert client.get(att1["audio_url"]).status_code == 200

    # 2. Record Take 2 on the same drill
    r2 = client.post(
        "/api/speak/evaluate",
        files={"audio": ("take2.webm", b"take-2-audio-bytes", "audio/webm")},
        data={
            "drill_id": drill["id"],
            "target_text": drill["target_phrase"],
            "duration_sec": "3.6",
        },
    )
    assert r2.status_code == 200
    att2 = r2.json()["attempt"]
    assert att2["audio_available"] is True

    # 3. Simulate 31-day retention expiry on Take 1's recording file on disk
    rec_files = list((tmp_path / "data").rglob(att1["audio_filename"]))
    assert len(rec_files) == 1
    expired_ts = time.time() - (31 * 24 * 3600)
    os.utime(rec_files[0], (expired_ts, expired_ts))

    # Fetching /api/speak/drills prunes expired file and degrades Take 1 cleanly while keeping Take 2 intact
    refreshed = client.get("/api/speak/drills").json()
    by_id = {a["id"]: a for a in refreshed["attempts"]}
    assert by_id[att1["id"]]["audio_available"] is False
    assert by_id[att1["id"]]["audio_expired"] is True
    assert by_id[att1["id"]]["audio_url"] == ""
    # Transcript, Pass-1 blurry spans, and fixes remain intact after audio expiry
    assert by_id[att1["id"]]["blind_heard"] == att1["blind_heard"]
    assert by_id[att1["id"]]["ambiguous_spans"] == ["pala llevar"]
    assert len(by_id[att1["id"]]["fixes"]) == 1
    assert client.get(f"/api/speak/recording/{att1['audio_filename']}").status_code == 404

    assert by_id[att2["id"]]["audio_available"] is True
    assert by_id[att2["id"]]["audio_expired"] is False
    assert client.get(by_id[att2["id"]]["audio_url"]).status_code == 200

    # 4. DELETE /api/speak/drills/{drill_id} works and second delete returns 404
    d_resp = client.delete(f"/api/speak/drills/{drill['id']}")
    assert d_resp.status_code == 200
    assert d_resp.json()["ok"] is True
    assert client.delete(f"/api/speak/drills/{drill['id']}").status_code == 404


def test_speak_and_watch_explicit_profile_id_isolation(tmp_path: Path) -> None:
    """Drills, speaking attempts, trouble spots, and videos stay strictly isolated across profiles."""
    client, _, _ = signed_in_client(tmp_path, youtube_api_key="yt-key-iso")
    profs = client.get("/api/profiles").json()
    es_prof = profs["active_profile"]

    # Create a second inactive French profile
    fr_prof = client.post(
        "/api/profiles",
        json={"preset_key": "french_travel", "activate": False},
    ).json()["profile"]
    assert fr_prof["id"] != es_prof["id"]

    # Create a drill explicitly scoped to French profile while Spanish remains active
    fr_drill_resp = client.post(
        "/api/speak/drills",
        json={
            "profile_id": fr_prof["id"],
            "title": "Paris Boulangerie Isolation Drill",
            "category": "scenario",
            "difficulty": "A2",
            "prompt": "Order a baguette in Paris.",
            "target_phrase": "Bonjour, une baguette tradition, s'il vous plaît.",
            "focus_sounds": ["nasal_vowels", "french_u"],
        },
    )
    assert fr_drill_resp.status_code == 200
    fr_drill = fr_drill_resp.json()["drill"]
    assert fr_drill["profile_id"] == fr_prof["id"]

    # Spanish profile drills must NOT see French drill; French profile drills MUST see it
    es_speak = client.get(f"/api/speak/drills?profile_id={es_prof['id']}").json()
    fr_speak = client.get(f"/api/speak/drills?profile_id={fr_prof['id']}").json()
    assert es_speak["profile_id"] == es_prof["id"]
    assert fr_speak["profile_id"] == fr_prof["id"]
    assert not any(d["id"] == fr_drill["id"] for d in es_speak["drills"])
    assert any(d["id"] == fr_drill["id"] for d in fr_speak["drills"])

    # Cross-profile speak evaluate mismatch (Spanish profile_id + French drill_id) rejected with 404
    bad_eval = client.post(
        "/api/speak/evaluate",
        files={"audio": ("bad.webm", b"audio-bytes", "audio/webm")},
        data={"profile_id": es_prof["id"], "drill_id": fr_drill["id"]},
    )
    assert bad_eval.status_code == 404

    # Evaluate speech scoped explicitly to French profile -> attempts & trouble spots stay strictly in French
    ok_eval = client.post(
        "/api/speak/evaluate",
        files={"audio": ("fr.webm", b"audio-bytes", "audio/webm")},
        data={"profile_id": fr_prof["id"], "drill_id": fr_drill["id"], "duration_sec": "2.9"},
    )
    assert ok_eval.status_code == 200
    assert ok_eval.json()["attempt"]["profile_id"] == fr_prof["id"]

    es_after = client.get(f"/api/speak/drills?profile_id={es_prof['id']}").json()
    fr_after = client.get(f"/api/speak/drills?profile_id={fr_prof['id']}").json()
    assert len(es_after["attempts"]) == 0
    assert len(es_after["trouble_spots"]) == 0
    assert len(fr_after["attempts"]) == 1
    assert len(fr_after["trouble_spots"]) == 1

    # Cross-profile trouble spot PATCH & drill DELETE are blocked (404)
    fr_trouble_id = fr_after["trouble_spots"][0]["id"]
    assert (
        client.patch(
            f"/api/trouble-spots/{fr_trouble_id}",
            json={"resolved": True, "profile_id": es_prof["id"]},
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/trouble-spots/{fr_trouble_id}",
            json={"resolved": True, "profile_id": fr_prof["id"]},
        ).status_code
        == 200
    )

    assert client.delete(f"/api/speak/drills/{fr_drill['id']}?profile_id={es_prof['id']}").status_code == 404
    assert client.delete(f"/api/speak/drills/{fr_drill['id']}?profile_id={fr_prof['id']}").status_code == 200

    # Unknown profile_id returns 404 on /api/speak/drills and /api/videos
    assert client.get("/api/speak/drills?profile_id=prof_does_not_exist").status_code == 404
    assert client.get("/api/videos?profile_id=prof_does_not_exist").status_code == 404

    # /api/videos honors explicit profile_id isolation
    client.post("/api/videos/add", json={"url": "https://youtu.be/isoVideo001"})
    es_vids = client.get(f"/api/videos?profile_id={es_prof['id']}").json()
    fr_vids = client.get(f"/api/videos?profile_id={fr_prof['id']}").json()
    assert len(es_vids["videos"]) == 1
    assert len(fr_vids["videos"]) == 0
