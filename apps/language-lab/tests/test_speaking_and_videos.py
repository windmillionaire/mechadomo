"""Speaking accent evaluation, cached TTS, recording security, and YouTube immersion workflow tests."""

from __future__ import annotations

import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from app.audio_coach import DIALECT_LABELS, GeminiAudioCoach, GeminiTTSClient
from app.main import create_language_app
from tests.conftest import (
    FakeAudioCoach,
    FakeRunner,
    FakeTTS,
    FakeYouTube,
    make_settings,
    signed_in_client,
)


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


def test_cross_user_profile_id_isolation_and_video_profile_scoping(tmp_path: Path) -> None:
    """User B cannot read/mutate User A profiles via profile_id, and video mutations stay scoped to target profile."""
    settings = make_settings(tmp_path, youtube_api_key="yt-key-cross-user")
    app = create_language_app(
        settings,
        audio_coach=FakeAudioCoach(settings),
        tts_client=FakeTTS(settings),
        youtube_curator=FakeYouTube(settings),
        runner=FakeRunner(),  # type: ignore[arg-type]
    )
    rt = app.state.runtime

    # User A (admin) signs in via dev-login
    client_a = TestClient(app)
    assert client_a.post("/api/auth/dev-login").status_code == 200
    a_es = client_a.get("/api/profiles").json()["active_profile"]
    a_fr = client_a.post(
        "/api/profiles",
        json={"preset_key": "french_travel", "activate": False},
    ).json()["profile"]

    # User A adds, analyzes, and mines a video explicitly targeting inactive French profile
    added = client_a.post(
        "/api/videos/add",
        json={"profile_id": a_fr["id"], "url": "https://youtu.be/frClip12345"},
    )
    assert added.status_code == 200
    fr_vid = added.json()["video"]
    assert fr_vid["profile_id"] == a_fr["id"]

    # Spanish active profile sees 0 videos; French profile sees the added video
    assert len(client_a.get(f"/api/videos?profile_id={a_es['id']}").json()["videos"]) == 0
    assert len(client_a.get(f"/api/videos?profile_id={a_fr['id']}").json()["videos"]) == 1

    # Analyzing and mining the French video keeps the mined card in French profile (not active Spanish)
    analyzed = client_a.post(f"/api/videos/{fr_vid['id']}/analyze")
    assert analyzed.status_code == 200
    kp = analyzed.json()["video"]["breakdown"]["key_phrases"][0]
    mined = client_a.post(
        f"/api/videos/{fr_vid['id']}/mine",
        json={
            "phrase": kp["phrase"],
            "meaning": kp["meaning"],
            "card_type": "speak",
            "start_sec": kp["start_sec"],
            "end_sec": kp["end_sec"],
        },
    )
    assert mined.status_code == 200
    assert mined.json()["card"]["profile_id"] == a_fr["id"]
    assert not any(c["id"] == mined.json()["card"]["id"] for c in client_a.get("/api/cards").json()["cards"])

    # User B (separate allowlisted member) signs in with a valid signed session cookie
    user_b = rt.db.upsert_user(
        email="member@example.com",
        name="Member Learner",
        picture="",
        role="member",
    )
    token_b = rt.signer.sign(
        {
            "uid": user_b["id"],
            "email": user_b["email"],
            "name": user_b["name"],
            "role": user_b["role"],
        }
    )
    client_b = TestClient(app)
    client_b.cookies.set(rt.signer.cookie_name, token_b)
    assert client_b.get("/api/me").status_code == 200

    # Cross-user access using User A's profile_id is strictly rejected (404) everywhere
    assert client_b.get(f"/api/speak/drills?profile_id={a_es['id']}").status_code == 404
    assert client_b.get(f"/api/speak/drills?profile_id={a_fr['id']}").status_code == 404
    assert client_b.get(f"/api/videos?profile_id={a_es['id']}").status_code == 404
    assert client_b.get(f"/api/videos?profile_id={a_fr['id']}").status_code == 404
    assert (
        client_b.post(
            "/api/videos/add",
            json={"profile_id": a_fr["id"], "url": "https://youtu.be/otherUser99"},
        ).status_code
        == 404
    )
    assert (
        client_b.post(
            "/api/videos/curate",
            json={"profile_id": a_fr["id"], "query": "paris"},
        ).status_code
        == 404
    )
    assert (
        client_b.post(
            "/api/cards/extract",
            data={"profile_id": a_fr["id"], "text": "Bonjour"},
        ).status_code
        == 404
    )
    assert (
        client_b.post(
            "/api/drills/extract",
            data={"profile_id": a_fr["id"], "text": "Cafe"},
        ).status_code
        == 404
    )


def test_dialect_dropdown_synced_with_backend_dialect_labels() -> None:
    """#card-voice-input options in index.html stay 100% synced with backend DIALECT_LABELS and TTS map."""
    html_path = Path(__file__).resolve().parents[1] / "app" / "static" / "index.html"
    html = html_path.read_text(encoding="utf-8")
    m = re.search(r'<select id="card-voice-input"[^>]*>([\s\S]*?)</select>', html)
    assert m is not None, "#card-voice-input select not found in index.html"
    option_values = re.findall(r'<option value="([^"]+)">', m.group(1))
    assert len(option_values) == len(set(option_values)), "Duplicate dialect options in #card-voice-input"
    assert set(option_values) == set(DIALECT_LABELS.keys())
    for required_code in ("es-419", "it-IT", "de-DE", "pt-BR"):
        assert required_code in option_values
        assert required_code in GeminiTTSClient.VOICE_BY_DIALECT


def test_watch_shadowing_console_and_spoiler_free_qa_runtime() -> None:
    """Verify Watch Repeat-and-Gap console (speed, speak-gap, ±0.5s nudges) and spoiler-free .tb-disclosure Q&A."""
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    watch_url = (static_dir / "js" / "views" / "watch.js").as_uri()
    state_url = (static_dir / "js" / "state.js").as_uri()

    # Markup & 360px coarse-pointer touch rules
    for token in (
        'id="watch-speed-toggle"',
        'data-playback-rate="0.75"',
        'data-playback-rate="0.85"',
        'data-playback-rate="1"',
        'id="watch-gap-toggle"',
        'data-loop-gap="off"',
        'data-loop-gap="2"',
        'data-loop-gap="4"',
        'data-loop-gap="auto"',
        'data-nudge-edge="start"',
        'data-nudge-edge="end"',
        'data-nudge-delta="-0.5"',
        'data-nudge-delta="0.5"',
        'id="loop-replay-btn"',
    ):
        assert token in html, f"Missing Watch console markup: {token}"
    assert "min-block-size: 44px;" in css
    assert ".comprehension-answer-disclosure" in css

    script = f"""
import module from "node:module";

const mockToolboxUi = `
export function createQueryEpoch() {{
  let seq = 0;
  return {{ next() {{ const id = ++seq; return {{ isCurrent: () => id === seq, signal: undefined }}; }} }};
}}
export function scrollIntoViewSafe() {{}}
export function showToast() {{}}
export function showUndoToast() {{}}
export function swapPanel(_r, fn) {{ fn?.(); }}
export function tbIcon() {{ return globalThis.document.createElement("span"); }}
export function formatModelLabel(m) {{ return String(m || ""); }}
export function getTimezoneHeaders() {{ return {{}}; }}
export function getEffectiveTimezone() {{ return "UTC"; }}
export function syncTimezoneCookie() {{}}
`;

module.registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === "toolbox-ui") {{
      return {{ url: "data:text/javascript," + encodeURIComponent(mockToolboxUi), shortCircuit: true }};
    }}
    return nextResolve(specifier, context);
  }},
}});

const elements = new Map();
function makeEl(tag = "div", id = "") {{
  const attrs = new Map();
  const listeners = new Map();
  const el = {{
    tagName: tag.toUpperCase(),
    id,
    open: false,
    hidden: false,
    disabled: false,
    className: "",
    textContent: "",
    value: "",
    dataset: {{}},
    style: {{ setProperty(k, v) {{ this[k] = v; }} }},
    children: [],
    classList: {{
      add() {{}},
      remove() {{}},
      toggle() {{}},
      contains() {{ return false; }},
    }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.get(k) ?? ""; }},
    removeAttribute(k) {{ attrs.delete(k); }},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    dispatch(type) {{
      for (const fn of listeners.get(type) || []) fn({{ target: el }});
    }},
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    querySelectorAll() {{ return []; }},
  }};
  if (id) elements.set(id, el);
  return el;
}}

let intervalFn = null;
globalThis.window = {{
  setInterval(fn) {{ intervalFn = fn; return 101; }},
  clearInterval() {{ intervalFn = null; }},
}};
globalThis.document = {{
  getElementById(id) {{
    if (!elements.has(id)) makeEl("div", id);
    return elements.get(id);
  }},
  createElement: (tag) => makeEl(tag),
  querySelectorAll: () => [],
}};

const {{ state }} = await import({state_url!r});
const {{
  formatClipTime,
  computeSpeakGapMs,
  nudgeLoopBounds,
  renderTheaterHeaderAndSheet,
  startVideoLoop,
  nudgeActiveLoop,
  stopVideoLoop,
}} = await import({watch_url!r});

// 1. Pure helpers
if (formatClipTime(0) !== "0:00" || formatClipTime(42.5) !== "0:42.5" || formatClipTime(65) !== "1:05") {{
  throw new Error("formatClipTime failed");
}}
if (computeSpeakGapMs("off", 10, 15) !== 0 || computeSpeakGapMs("2", 10, 15) !== 2000 || computeSpeakGapMs("4", 10, 15) !== 4000) {{
  throw new Error("computeSpeakGapMs fixed modes failed");
}}
if (computeSpeakGapMs("auto", 10, 14) !== 4000 || computeSpeakGapMs("auto", 0, 1) !== 2000 || computeSpeakGapMs("auto", 0, 20) !== 8000) {{
  throw new Error("computeSpeakGapMs auto clamp failed");
}}
const n1 = nudgeLoopBounds(42, 47, {{ edge: "start", delta: -0.5 }});
if (n1.start_sec !== 41.5 || n1.end_sec !== 47 || !n1.changed) throw new Error("start -0.5s failed");
const n2 = nudgeLoopBounds(0, 5, {{ edge: "start", delta: -0.5 }});
if (n2.start_sec !== 0 || n2.changed) throw new Error("start clamp at 0 failed");
const n3 = nudgeLoopBounds(42, 43, {{ edge: "end", delta: -0.5, minSpan: 1 }});
if (n3.end_sec !== 43 || n3.changed) throw new Error("minSpan clamp failed");
const n4 = nudgeLoopBounds(42, 49.5, {{ edge: "end", delta: 0.5, maxDuration: 50 }});
if (n4.end_sec !== 50 || !n4.changed) throw new Error("end +0.5s within maxDuration failed");
const n5 = nudgeLoopBounds(42, 50, {{ edge: "end", delta: 0.5, maxDuration: 50 }});
if (n5.end_sec !== 50 || n5.changed) throw new Error("end clamp at maxDuration failed");

// 2. Spoiler-free Comprehension Check: answers sealed inside collapsed <details class="tb-disclosure">
state.activeVideo = {{
  id: "vid_1",
  youtube_id: "dQw4w9WgXcQ",
  title: "Tapas Vlog",
  channel: "Madrid TV",
  duration_sec: 120,
  status: "queued",
  breakdown: {{
    summary: "Ordering tapas.",
    key_phrases: [{{ id: "kp_1", start_sec: 42, end_sec: 47, timestamp: "0:42", phrase: "Ponme una caña.", meaning: "Get me a beer." }}],
    comprehension_checks: [
      {{ question: "What did she order first?", answer: "Una caña y bravas." }},
      {{ question: "Where was the café?", answer: "In Gràcia." }},
    ],
  }},
}};
renderTheaterHeaderAndSheet();

function walk(node, out = []) {{
  out.push(node);
  for (const ch of node.children || []) walk(ch, out);
  return out;
}}
const sheetNodes = walk(document.getElementById("theater-study-sheet"));
const answerDisclosures = sheetNodes.filter(
  (n) => n.tagName === "DETAILS" && String(n.className).includes("tb-disclosure") && String(n.className).includes("comprehension-answer-disclosure")
);
if (answerDisclosures.length !== 2) throw new Error("Expected 2 spoiler-free answer disclosures, got " + answerDisclosures.length);
if (answerDisclosures.some((d) => d.open !== false)) throw new Error("Answer disclosures must start collapsed");
const firstSummary = answerDisclosures[0].children.find((c) => c.tagName === "SUMMARY");
const firstBody = answerDisclosures[0].children.find((c) => String(c.className).includes("comprehension-answer-body"));
if (!firstSummary || firstSummary.textContent !== "Reveal answer") throw new Error("Missing Reveal answer summary");
if (!firstBody || firstBody.textContent !== "Una caña y bravas.") throw new Error("Missing answer text inside disclosure");

// 3. Repeat-and-gap loop lifecycle with speed 0.85x, 2s speak gap, and ±0.5s nudges
const playerLog = [];
let mockTime = 42;
let mockPlayerState = 1;
state.ytPlayer = {{
  setPlaybackRate(r) {{ playerLog.push(["rate", r]); }},
  seekTo(t) {{ mockTime = t; playerLog.push(["seek", t]); }},
  playVideo() {{ mockPlayerState = 1; playerLog.push(["play"]); }},
  pauseVideo() {{ mockPlayerState = 2; playerLog.push(["pause"]); }},
  getCurrentTime() {{ return mockTime; }},
  getPlayerState() {{ return mockPlayerState; }},
  getDuration() {{ return 120; }},
}};
state.loopPlaybackRate = 0.85;
state.loopGapMode = "2";
startVideoLoop({{ id: "kp_1", phrase: "Ponme una caña.", start_sec: 42, end_sec: 47 }});
if (!playerLog.some(([k, v]) => k === "rate" && v === 0.85)) throw new Error("Expected 0.85 playback rate applied");
if (document.getElementById("loop-start-readout").textContent !== "0:42") throw new Error("Start readout mismatch");
if (document.getElementById("loop-end-readout").textContent !== "0:47") throw new Error("End readout mismatch");

// First tick inside clip clears seek-hold guard
mockTime = 42.5;
intervalFn();
if (state.loopSeekHoldUntil !== 0) throw new Error("Expected seek hold cleared once inside clip");

// Reach end_sec -> enters speak-gap pause (pauses player, shows gap bar & replay button)
mockTime = 47.1;
intervalFn();
if (mockPlayerState !== 2 || state.loopGapEndsAt <= 0) throw new Error("Expected speak-gap pause on reaching end_sec");
if (document.getElementById("loop-gap-progress-wrap").hidden !== false) throw new Error("Expected gap progress visible");
if (document.getElementById("loop-replay-btn").hidden !== false) throw new Error("Expected Replay Now button visible");

// Gap expires -> resumes cleanly from start_sec with playback rate
state.loopGapEndsAt = Date.now() - 10;
intervalFn();
if (mockPlayerState !== 1 || mockTime !== 42 || state.loopGapEndsAt !== 0) throw new Error("Expected automatic resume after speak gap");

// Async iframe seek-lag protection: stale getCurrentTime() >= end_sec right after resume must NOT double-pause
mockTime = 47.1;
intervalFn();
if (mockPlayerState !== 1 || state.loopGapEndsAt !== 0) throw new Error("Seek-lag guard failed: double-triggered speak gap");

// Once seek settles inside clip, normal playback resumes
mockTime = 42.2;
intervalFn();
if (state.loopSeekHoldUntil !== 0) throw new Error("Seek-lag guard did not clear after seek settled");

// Nudge start -0.5s and end +0.5s
nudgeActiveLoop("start", -0.5);
nudgeActiveLoop("end", 0.5);
if (state.loopPhrase.start_sec !== 41.5 || state.loopPhrase.end_sec !== 47.5) throw new Error("Nudge active loop failed");
if (document.getElementById("loop-start-readout").textContent !== "0:41.5") throw new Error("Start nudge readout failed");
if (document.getElementById("loop-end-readout").textContent !== "0:47.5") throw new Error("End nudge readout failed");

stopVideoLoop();
if (state.loopPhrase !== null || document.getElementById("loop-status-bar").hidden !== true) throw new Error("stopVideoLoop cleanup failed");
console.log("WATCH_CONSOLE_OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Watch console Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "WATCH_CONSOLE_OK" in proc.stdout
