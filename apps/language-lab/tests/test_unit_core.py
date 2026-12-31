"""Pure unit tests for FSRS scheduling, YouTube parsing, WAV wrapping, and proposal sanitization."""

from __future__ import annotations

import struct
import wave
from datetime import UTC, datetime, timedelta
from io import BytesIO

from app.audio_coach import _wrap_pcm_as_wav
from app.fsrs import (
    extract_fsrs_snapshot,
    forecast_due_load,
    is_leech,
    leitner_box,
    preview_intervals,
    restore_fsrs_snapshot,
    schedule_review,
)
from app.prompts import StreamingProposalSanitizer, extract_proposals
from app.youtube import extract_youtube_id, parse_iso8601_duration


def test_fsrs_progression_and_lapse() -> None:
    t0 = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    previews = preview_intervals(None, now=t0)
    assert set(previews.keys()) == {"1", "2", "3", "4"}
    assert previews["1"] == "10m"

    r1 = schedule_review(None, 3, now=t0)
    assert r1["state"] == "review"
    assert r1["reps"] == 1
    assert r1["interval_days"] >= 1.0

    r2 = schedule_review(r1, 4, now=t0 + timedelta(days=r1["interval_days"]))
    assert r2["reps"] == 2
    assert r2["interval_days"] > r1["interval_days"]

    lapse = schedule_review(r2, 1, now=t0 + timedelta(days=r1["interval_days"] + 5))
    assert lapse["state"] == "relearning"
    assert lapse["lapses"] == 1
    assert lapse["interval_label"] == "10m"

    # CORE-3 FSRS diagnostics & snapshot round-trip
    assert leitner_box({"state": "new", "reps": 0}) == 1
    assert leitner_box(lapse) == 2
    assert leitner_box({"state": "review", "reps": 4, "interval_days": 10.0}) == 3
    assert leitner_box({"state": "review", "reps": 8, "interval_days": 28.0}) == 4
    assert leitner_box({"state": "review", "reps": 12, "interval_days": 75.0}) == 5
    assert is_leech(2, threshold=3) is False
    assert is_leech(3, threshold=3) is True
    snap = extract_fsrs_snapshot(r2)
    restored = restore_fsrs_snapshot(snap)
    assert restored["stability"] == r2["stability"]
    assert restored["reps"] == r2["reps"]
    forecast = forecast_due_load([r1, r2], "UTC", days=7, now=t0)
    assert len(forecast) == 7


def test_youtube_url_and_duration_parsing() -> None:
    assert extract_youtube_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_youtube_id("https://youtu.be/dQw4w9WgXcQ?t=12") == "dQw4w9WgXcQ"
    assert extract_youtube_id("https://m.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert parse_iso8601_duration("PT7M42S") == 462
    assert parse_iso8601_duration("PT1H2M5S") == 3725


def test_pcm_wav_wrapping_creates_valid_riff() -> None:
    pcm = struct.pack("<100h", *([0] * 100))
    wav_bytes = _wrap_pcm_as_wav(pcm, sample_rate=24000)
    assert wav_bytes[:4] == b"RIFF"
    with wave.open(BytesIO(wav_bytes), "rb") as wf:
        assert wf.getframerate() == 24000
        assert wf.getnchannels() == 1


def test_streaming_proposal_sanitizer_zero_leak() -> None:
    san = StreamingProposalSanitizer()
    s1, ev1 = san.feed_snapshot("Hello!\n```language-pro")
    assert "```" not in s1
    assert ev1 is not None and ev1["building"] is True

    full = (
        'Hello!\n```language-proposal\n{"kind":"add_cards","title":"Tapas","payload":{"cards":[]}}\n```\nDone!'
    )
    s2, _ = san.feed_snapshot(full)
    assert "language-proposal" not in s2
    prose, props = extract_proposals(full)
    assert prose == "Hello!\n\nDone!"
    assert len(props) == 1
    assert props[0]["kind"] == "add_cards"
