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
