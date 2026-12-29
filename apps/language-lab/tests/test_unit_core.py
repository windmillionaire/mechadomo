"""Pure unit tests for FSRS scheduling, YouTube parsing, WAV wrapping, and proposal sanitization."""

from __future__ import annotations

import struct
import wave
from datetime import UTC, datetime, timedelta
from io import BytesIO

from app.audio_coach import _wrap_pcm_as_wav
from app.fsrs import preview_intervals, schedule_review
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
