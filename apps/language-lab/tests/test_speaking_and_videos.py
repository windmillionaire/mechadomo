"""Speaking accent evaluation, cached TTS, recording security, and YouTube immersion workflow tests."""

from __future__ import annotations

import json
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
    FakeMemoryBridge,
    FakeRunner,
    FakeTTS,
    FakeYouTube,
    make_settings,
    signed_in_client,
)


def test_two_pass_neon_and_fast_helium_accent_evaluation_and_trouble_log(tmp_path: Path) -> None:
    client, coach, tts = signed_in_client(tmp_path)
    drill = client.get("/api/speak/drills").json()["drills"][0]
    target_phrase = drill["target_phrase"] or "Hola, un café con hielo para llevar."

    # Test iOS audio/mp4 upload in Neon 2-Pass mode
    res = client.post(
        "/api/speak/evaluate",
        files={"audio": ("speech.m4a", b"fake-mp4-audio-bytes", "audio/mp4")},
        data={"drill_id": drill["id"], "target_text": target_phrase, "duration_sec": "3.4"},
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

    # Legacy PATCH /api/preferences route removed (consolidated onto PATCH /api/suite/app-settings)
    assert client.patch("/api/preferences", json={"accent_mode": "fast"}).status_code == 404

    # Switch preference to Fast mode via unified settings route
    pref = client.patch("/api/suite/app-settings", json={"values": {"accent_mode": "fast"}})
    assert pref.status_code == 200
    assert pref.json()["values"]["accent_mode"] == "fast"
    res_fast = client.post(
        "/api/speak/evaluate",
        files={"audio": ("speech.webm", b"fake-webm-bytes", "audio/webm;codecs=opus")},
        data={"target_text": target_phrase, "duration_sec": "2.1"},
    )
    assert res_fast.status_code == 200
    assert res_fast.json()["attempt"]["eval_mode"] == "fast"
    assert len(coach.calls) == 2

    # Retired card TTS route returns 404; phrase TTS caches to disk on second fetch
    assert client.get("/api/tts/card/crd_retired").status_code == 404
    t1 = client.post(
        "/api/tts/phrase",
        json={"text": target_phrase, "voice_dialect": "es-MX", "speed": "normal"},
    )
    assert t1.status_code == 200
    assert t1.headers.get("x-tts-cached") == "0"
    t2 = client.post(
        "/api/tts/phrase",
        json={"text": target_phrase, "voice_dialect": "es-MX", "speed": "normal"},
    )
    assert t2.status_code == 200
    assert t2.headers.get("x-tts-cached") == "1"
    assert tts.synth_count == 1


def test_youtube_curate_paste_analyze_and_mine_to_flashcards(tmp_path: Path) -> None:
    client, _, _ = signed_in_client(tmp_path, youtube_api_key="yt-key-123")

    cur = client.post("/api/videos/curate", json={"query": "Barcelona tapas", "topic_tag": "Food"}).json()
    assert cur["added_count"] == 1
    vid = cur["videos"][0]
    vid_id = vid["id"]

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
    assert mined["ok"] is True
    assert mined["card"]["source_app"] == "language"
    assert "YouTube Immersion" in mined["card"]["tags"]
    assert mined["card"]["source_ref"]["video_id"] == vid["youtube_id"]
    assert "#tab=watch&" in mined["card"]["source_url"]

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
        memory_client=FakeMemoryBridge(),
    )
    rt = app.state.runtime

    # User A (admin) signs in via dev-login
    client_a = TestClient(app)
    assert client_a.post("/api/auth/dev").status_code == 200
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
    assert mined.json()["card"]["source_id"] == a_fr["id"]
    assert mined.json()["card"]["deck"] == a_fr["name"]
    assert not any(
        c["id"] == mined.json()["card"]["id"]
        for c in client_a.get(f"/api/memory/refs?source_id={a_es['id']}").json()["cards"]
    )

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
            "/api/drills/extract",
            data={"profile_id": a_fr["id"], "text": "Cafe"},
        ).status_code
        == 404
    )


def test_dialect_dropdown_synced_with_backend_dialect_labels() -> None:
    """Backend DIALECT_LABELS stay synced with shared toolbox_core.tts VOICE_BY_DIALECT."""
    from toolbox_core.tts import DIALECT_LABELS as CORE_DIALECT_LABELS

    assert set(DIALECT_LABELS.keys()) == set(CORE_DIALECT_LABELS.keys())
    for required_code in ("es-MX", "es-ES", "es-419", "ca", "fr-FR", "ja-JP", "it-IT", "de-DE", "pt-BR"):
        assert required_code in DIALECT_LABELS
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
export function createCardActions({{ primary = [], overflow = [], ariaLabel = "Card actions", className = "" }} = {{}}) {{
  const bar = globalThis.document.createElement("div");
  bar.className = "tb-card-actions" + (className ? " " + className : "");
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", ariaLabel);
  for (const act of primary) {{
    if (!act || act.hidden) continue;
    const btn = globalThis.document.createElement("button");
    btn.className = "tb-card-act" + (act.variant ? " is-" + act.variant : "") + (act.active ? " is-active" : "") + (act.className ? " " + act.className : "");
    btn.dataset = {{ ...(act.dataset || {{}}), icon: act.icon || "" }};
    btn.textContent = act.label;
    if (act.disabled) btn.disabled = true;
    bar.append(btn);
  }}
  if (Array.isArray(overflow) && overflow.length > 0) {{
    const more = globalThis.document.createElement("button");
    more.className = "tb-card-act tb-card-act-more";
    bar.append(more);
  }}
  return bar;
}}
export function scrollIntoViewSafe() {{}}
export function openRememberDialog() {{}}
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
  mountVideoPlayer,
  renderTheaterHeaderAndSheet,
  startVideoLoop,
  nudgeActiveLoop,
  stopVideoLoop,
}} = await import({watch_url!r});

// 0. YouTube Error 153 guard: origin in playerVars + strict-origin-when-cross-origin on YT & fallback iframes
globalThis.window.location = {{ origin: "https://language.example.com" }};
let capturedYtOpts = null;
const mockYtIframe = makeEl("iframe");
const mockAsyncIframe = makeEl("iframe");
let readyIframe = mockYtIframe;
globalThis.window.YT = {{
  Player: function MockYTPlayer(_id, opts) {{
    capturedYtOpts = opts;
    this.getIframe = () => readyIframe;
    this.setPlaybackRate = () => {{}};
  }},
}};
await mountVideoPlayer("dQw4w9WgXcQ");
if (!capturedYtOpts || capturedYtOpts.playerVars?.origin !== "https://language.example.com") {{
  throw new Error("Expected window.location.origin in YT.Player playerVars");
}}
if (
  mockYtIframe.referrerPolicy !== "strict-origin-when-cross-origin" ||
  mockYtIframe.getAttribute("referrerpolicy") !== "strict-origin-when-cross-origin"
) {{
  throw new Error("Expected referrerpolicy set immediately on YT.Player iframe");
}}
readyIframe = mockAsyncIframe;
capturedYtOpts.events.onReady({{ target: {{ getIframe: () => mockAsyncIframe }} }});
if (
  mockAsyncIframe.referrerPolicy !== "strict-origin-when-cross-origin" ||
  mockAsyncIframe.getAttribute("referrerpolicy") !== "strict-origin-when-cross-origin"
) {{
  throw new Error("Expected referrerpolicy set inside YT.Player onReady");
}}
globalThis.window.YT = {{
  Player: function FailingYTPlayer() {{
    throw new Error("YT init failed");
  }},
}};
await mountVideoPlayer("dQw4w9WgXcQ");
const fallbackIframe = document.getElementById("yt-player-mount").children[0];
if (
  !fallbackIframe ||
  fallbackIframe.tagName !== "IFRAME" ||
  fallbackIframe.referrerPolicy !== "strict-origin-when-cross-origin" ||
  fallbackIframe.getAttribute("referrerpolicy") !== "strict-origin-when-cross-origin"
) {{
  throw new Error("Expected referrerpolicy set on fallback YouTube iframe");
}}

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

// 2. Spoiler-free Comprehension Check & Wave 4 flush .tb-card-actions on Theater Key Phrases
state.memoryEnabled = true;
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
const phraseBars = sheetNodes.filter((n) => String(n.className).includes("tb-card-actions"));
if (phraseBars.length !== 1) throw new Error("Expected 1 flush .tb-card-actions on key phrase, got " + phraseBars.length);
const phraseBtns = phraseBars[0].children;
if (phraseBtns.map((b) => b.textContent).join("|") !== "Loop Clip|Shadow|Mine Card") {{
  throw new Error("Unexpected key phrase actions: " + phraseBtns.map((b) => b.textContent).join("|"));
}}
if (phraseBtns.map((b) => b.dataset.icon).join("|") !== "retry|play|memory") {{
  throw new Error("Unexpected key phrase icons: " + phraseBtns.map((b) => b.dataset.icon).join("|"));
}}
if (phraseBtns.some((b) => String(b.className).includes("tb-card-act-more"))) {{
  throw new Error("Key phrase card with 3 actions must not render overflow menu");
}}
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


def test_watch_curate_ui_gated_when_youtube_key_unset(tmp_path: Path) -> None:
    """LANGUAGE-1: Watch hides curate controls and switches empty-state copy when YOUTUBE_API_KEY is unset."""
    client_no_key, _, _ = signed_in_client(tmp_path / "nokey", youtube_api_key="")
    res_no_key = client_no_key.get("/api/videos").json()
    assert res_no_key["youtube_search_configured"] is False

    client_keyed, _, _ = signed_in_client(tmp_path / "keyed", youtube_api_key="yt-key-configured")
    res_keyed = client_keyed.get("/api/videos").json()
    assert res_keyed["youtube_search_configured"] is True

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    assert 'id="watch-mobile-triggers"' in html
    assert 'id="watch-curate-hint"' in html
    assert ".watch-mobile-triggers.no-curate" in css

    watch_url = (static_dir / "js" / "views" / "watch.js").as_uri()
    state_url = (static_dir / "js" / "state.js").as_uri()

    script = f"""
import module from "node:module";

const mockToolboxUi = `
export function createQueryEpoch() {{
  let seq = 0;
  return {{ next() {{ const id = ++seq; return {{ isCurrent: () => id === seq, signal: undefined }}; }} }};
}}
export function createCardActions({{ primary = [], overflow = [], ariaLabel = "Card actions", className = "" }} = {{}}) {{
  const bar = globalThis.document.createElement("div");
  bar.className = "tb-card-actions" + (className ? " " + className : "");
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", ariaLabel);
  for (const act of primary) {{
    if (!act || act.hidden) continue;
    const btn = globalThis.document.createElement("button");
    btn.className = "tb-card-act" + (act.variant ? " is-" + act.variant : "") + (act.active ? " is-active" : "") + (act.className ? " " + act.className : "");
    btn.dataset = {{ ...(act.dataset || {{}}), icon: act.icon || "" }};
    btn.textContent = act.label;
    if (act.disabled) btn.disabled = true;
    bar.append(btn);
  }}
  if (Array.isArray(overflow) && overflow.length > 0) {{
    const more = globalThis.document.createElement("button");
    more.className = "tb-card-act tb-card-act-more";
    bar.append(more);
  }}
  return bar;
}}
export function scrollIntoViewSafe() {{}}
export function openRememberDialog() {{}}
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
  const classes = new Set();
  const el = {{
    tagName: tag.toUpperCase(),
    id,
    open: false,
    hidden: false,
    className: "",
    textContent: "",
    style: {{}},
    children: [],
    classList: {{
      add(c) {{ classes.add(c); }},
      remove(c) {{ classes.delete(c); }},
      toggle(c, force) {{
        if (force === undefined) {{ if (classes.has(c)) classes.delete(c); else classes.add(c); }}
        else if (force) classes.add(c);
        else classes.delete(c);
      }},
      contains(c) {{ return classes.has(c); }},
    }},
    setAttribute() {{}},
    addEventListener() {{}},
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    querySelectorAll() {{ return []; }},
  }};
  if (id) elements.set(id, el);
  return el;
}}

globalThis.window = globalThis;
globalThis.document = {{
  getElementById(id) {{
    if (!elements.has(id)) makeEl("div", id);
    return elements.get(id);
  }},
  createElement: (tag) => makeEl(tag),
  querySelectorAll: () => [],
}};

const {{ state }} = await import({state_url!r});
const {{ renderWatchTab, syncWatchCurateVisibility }} = await import({watch_url!r});

function allText(node) {{
  return [node.textContent || "", ...(node.children || []).map(allText)].join(" ");
}}

state.videos = [];
state.suggestedQueries = [{{ topic: "Tapas", query: "spanish tapas" }}];

// Unconfigured: curate controls hidden, mobile triggers .no-curate, hint shown, paste-URL empty state
syncWatchCurateVisibility(false);
renderWatchTab();
if (document.getElementById("video-curate-row").hidden !== true) throw new Error("Expected #video-curate-row hidden");
if (document.getElementById("watch-open-curate-btn").hidden !== true) throw new Error("Expected #watch-open-curate-btn hidden");
if (!document.getElementById("watch-mobile-triggers").classList.contains("no-curate")) throw new Error("Expected .no-curate on mobile triggers");
if (document.getElementById("watch-curate-hint").hidden !== false) throw new Error("Expected #watch-curate-hint visible");
if (document.getElementById("video-curate-chips").children.length !== 0) throw new Error("Expected 0 curate chips when unconfigured");
const unconfText = allText(document.getElementById("video-grid"));
if (unconfText.includes("Pick a topic") || !unconfText.includes("Paste a YouTube URL")) {{
  throw new Error("Expected paste-URL empty copy, got: " + unconfText);
}}

// Configured: curate controls visible, hint hidden, chips rendered
syncWatchCurateVisibility(true);
renderWatchTab();
if (document.getElementById("video-curate-row").hidden !== false) throw new Error("Expected #video-curate-row visible");
if (document.getElementById("watch-open-curate-btn").hidden !== false) throw new Error("Expected #watch-open-curate-btn visible");
if (document.getElementById("watch-mobile-triggers").classList.contains("no-curate")) throw new Error("Did not expect .no-curate when configured");
if (document.getElementById("watch-curate-hint").hidden !== true) throw new Error("Expected #watch-curate-hint hidden");
if (document.getElementById("video-curate-chips").children.length !== 1) throw new Error("Expected 1 curate chip when configured");
const confText = allText(document.getElementById("video-grid"));
if (!confText.includes("Pick a topic")) throw new Error("Expected topic empty copy when configured, got: " + confText);

// Wave 4: Watch Video cards use flush .tb-card-actions with 2 direct actions and ZERO overflow menu
state.videos = [
  {{
    id: "vid_1",
    youtube_id: "dQw4w9WgXcQ",
    title: "Madrid Café Morning",
    channel: "Local Spanish",
    topic_tag: "Cafés",
    duration_sec: 185,
    breakdown: {{ key_phrases: [{{ id: "kp_1", phrase: "Un cortado", meaning: "A cortado" }}] }},
  }},
];
renderWatchTab();
const vCard = document.getElementById("video-grid").children[0];
const vFooter = vCard.children.find((c) => String(c.className).includes("tb-card-actions"));
if (!vFooter) throw new Error("Expected flush .tb-card-actions on video card");
if (vFooter.children.map((b) => b.textContent).join("|") !== "Study & Shadow|Remove") {{
  throw new Error("Unexpected video card actions: " + vFooter.children.map((b) => b.textContent).join("|"));
}}
if (vFooter.children.map((b) => b.dataset.icon).join("|") !== "play|trash") {{
  throw new Error("Unexpected video card icons: " + vFooter.children.map((b) => b.dataset.icon).join("|"));
}}
if (vFooter.children.some((b) => String(b.className).includes("tb-card-act-more"))) {{
  throw new Error("Video card with 2 actions must not render overflow menu");
}}

console.log("WATCH_GATE_OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Watch gate Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "WATCH_GATE_OK" in proc.stdout


def test_speak_video_shadow_profile_resolution_and_focus_sounds(tmp_path: Path) -> None:
    """LANGUAGE-4: video_id resolves profile & video_title in Speak Lab; drills persist focus_sounds."""
    from app.extractor import _DRILL_EXTRACT_SCHEMA

    assert "focus_sounds" in _DRILL_EXTRACT_SCHEMA["properties"]
    assert "focus_sounds" in _DRILL_EXTRACT_SCHEMA["required"]

    client, _, _ = signed_in_client(tmp_path, youtube_api_key="yt-shadow")
    es_prof = client.get("/api/profiles").json()["active_profile"]
    fr_prof = client.post(
        "/api/profiles",
        json={"preset_key": "french_travel", "activate": False},
    ).json()["profile"]

    # Add a video on the inactive French profile
    fr_vid = client.post(
        "/api/videos/add",
        json={"profile_id": fr_prof["id"], "url": "https://youtu.be/frShdw12345"},
    ).json()["video"]

    # 1. Evaluating speech with video_id (without profile_id) resolves the French video's profile & video_title
    res = client.post(
        "/api/speak/evaluate",
        files={"audio": ("shadow.webm", b"shadow-audio-bytes", "audio/webm")},
        data={"video_id": fr_vid["id"], "target_text": "Bonjour", "duration_sec": "3.1"},
    )
    assert res.status_code == 200
    att = res.json()["attempt"]
    assert att["profile_id"] == fr_prof["id"]
    assert att["video_id"] == fr_vid["id"]
    assert att["video_title"] == fr_vid["title"]

    # 2. Cross-profile mismatch (Spanish profile_id + French video_id) is rejected with 404
    bad_mismatch = client.post(
        "/api/speak/evaluate",
        files={"audio": ("shadow.webm", b"shadow-audio-bytes", "audio/webm")},
        data={"profile_id": es_prof["id"], "video_id": fr_vid["id"]},
    )
    assert bad_mismatch.status_code == 404

    # 3. Unknown video_id returns 404
    bad_missing = client.post(
        "/api/speak/evaluate",
        files={"audio": ("shadow.webm", b"shadow-audio-bytes", "audio/webm")},
        data={"video_id": "vid_does_not_exist"},
    )
    assert bad_missing.status_code == 404

    # 4. GET /api/speak/drills hydrates video_title on attempts for French profile
    fr_speak = client.get(f"/api/speak/drills?profile_id={fr_prof['id']}").json()
    assert len(fr_speak["attempts"]) == 1
    assert fr_speak["attempts"][0]["video_title"] == fr_vid["title"]
    assert len(client.get(f"/api/speak/drills?profile_id={es_prof['id']}").json()["attempts"]) == 0

    # 5. HTML autofill guard + placeholder length on #drill-focus-sounds-input + Node runtime checks
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    m = re.search(r'<input\b[^>]*id="drill-focus-sounds-input"[^>]*>', html)
    assert m is not None, "#drill-focus-sounds-input missing in index.html"
    tag_html = m.group(0)
    for attr in (
        'autocomplete="off"',
        'data-1p-ignore="true"',
        'data-lpignore="true"',
        'data-bwignore="true"',
        'data-form-type="other"',
    ):
        assert attr in tag_html, f"Missing autofill guard {attr} on #drill-focus-sounds-input"
    ph = re.search(r'placeholder="([^"]+)"', tag_html)
    assert ph is not None and len(ph.group(1)) <= 30

    # Wave 4 polish: Speak recorder row uses flush .tb-card-actions + .tb-card-drawer + header #speak-timer
    assert 'class="recorder-controls tb-card-actions"' in html
    assert 'id="speak-record-btn" class="tb-card-act is-primary record-btn"' in html
    assert '<span id="speak-record-label">Record</span>' in html
    assert 'id="speak-model-normal-btn" class="tb-card-act" hidden' in html
    assert '<span>Native</span>' in html
    assert 'id="speak-model-slow-btn" class="tb-card-act" hidden' in html
    assert '<span>0.75× Slow</span>' in html
    assert 'id="speak-result-host" class="speak-result-host tb-card-drawer" hidden' in html
    recorder_block = re.search(
        r'<div class="recorder-controls tb-card-actions"[\s\S]*?</div>',
        html,
    )
    assert recorder_block is not None and 'id="speak-timer"' not in recorder_block.group(0)
    title_row_block = re.search(
        r'<div class="speak-stage-title-row">[\s\S]*?</div>',
        html,
    )
    assert title_row_block is not None and 'id="speak-timer"' in title_row_block.group(0)

    speak_url = (static_dir / "js" / "views" / "speak.js").as_uri()
    dialogs_url = (static_dir / "js" / "modals" / "dialogs.js").as_uri()
    script = f"""
import module from "node:module";

const mockToolboxUi = `
export function createCardActions({{ primary = [], overflow = [], ariaLabel = "Card actions", className = "" }} = {{}}) {{
  const bar = globalThis.document.createElement("div");
  bar.className = "tb-card-actions" + (className ? " " + className : "");
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", ariaLabel);
  for (const act of primary) {{
    if (!act || act.hidden) continue;
    const btn = globalThis.document.createElement("button");
    btn.className = "tb-card-act" + (act.variant ? " is-" + act.variant : "");
    btn.dataset = {{ ...(act.dataset || {{}}), icon: act.icon || "" }};
    btn.textContent = act.label;
    bar.append(btn);
  }}
  if (Array.isArray(overflow) && overflow.length > 0) {{
    const more = globalThis.document.createElement("button");
    more.className = "tb-card-act tb-card-act-more";
    bar.append(more);
  }}
  return bar;
}}
export function createQueryEpoch() {{ return {{ next() {{ return {{ isCurrent: () => true, signal: undefined }}; }} }}; }}
export function preserveViewportState(_s, fn) {{ fn?.(); }}
export function showToast() {{}}
export function showUndoToast() {{}}
export function tbIcon() {{ return globalThis.document.createElement("span"); }}
export function attachAutofillPane() {{ return {{ open() {{}}, reset() {{}}, setMode() {{}}, setStatus() {{}}, runExtract() {{}} }}; }}
export function closeDialog() {{}}
export function confirmDialog() {{ return Promise.resolve(true); }}
export function disableAutofill(el) {{ return el; }}
export function flushPendingUndoCommits() {{}}
export function focusIfFinePointer() {{}}
export function openDialog() {{}}
export function openRememberDialog() {{}}
export function scrollIntoViewSafe() {{}}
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

const {{ state }} = await import({(static_dir / "js" / "state.js").as_uri()!r});
const {{ formatAttemptContextLabel, renderSpeakTab }} = await import({speak_url!r});
const {{ parseFocusSoundsInput }} = await import({dialogs_url!r});

const elements = new Map();
function makeEl(tag = "div", id = "") {{
  const attrs = new Map();
  const el = {{
    tagName: tag.toUpperCase(),
    id,
    hidden: false,
    disabled: false,
    className: "",
    textContent: "",
    value: "",
    dataset: {{}},
    style: {{}},
    children: [],
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.get(k) ?? ""; }},
    addEventListener() {{}},
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    querySelector: () => null,
    querySelectorAll: () => [],
  }};
  if (id) elements.set(id, el);
  return el;
}}
globalThis.window = {{ location: {{ origin: "https://language.example.com" }} }};
globalThis.document = {{
  getElementById(id) {{
    if (!elements.has(id)) makeEl("div", id);
    return elements.get(id);
  }},
  createElement: (tag) => makeEl(tag),
  querySelector: () => null,
  querySelectorAll: () => [],
}};

const parsed = parseFocusSoundsInput("Single-tap R, pure vowels; single_tap_r\\nrolled-rr");
if (JSON.stringify(parsed) !== JSON.stringify(["single_tap_r", "pure_vowels", "rolled_rr"])) {{
  throw new Error("parseFocusSoundsInput failed: " + JSON.stringify(parsed));
}}

if (formatAttemptContextLabel({{ video_id: "vid_1", video_title: "Tapas Vlog" }}) !== "Shadow · Tapas Vlog") {{
  throw new Error("Expected hydrated video title label");
}}
if (formatAttemptContextLabel({{ video_id: "vid_2" }}, {{ videoTitleById: new Map([["vid_2", "Paris Café"]]) }}) !== "Shadow · Paris Café") {{
  throw new Error("Expected videoTitleById fallback label");
}}
if (formatAttemptContextLabel({{ video_id: "vid_deleted" }}) !== "Video shadow") {{
  throw new Error("Expected Video shadow fallback");
}}
if (formatAttemptContextLabel({{ card_id: "crd_1" }}) !== "Card check") {{
  throw new Error("Expected Card check label");
}}
if (formatAttemptContextLabel({{}}) !== "Free speak") {{
  throw new Error("Expected Free speak label");
}}

// Wave 4: Accent Trouble Spots use flush .tb-card-actions (<=2 direct actions, zero overflow); single-action drills stay untouched
state.memoryEnabled = true;
state.profile = {{ id: "prof_1", name: "Spanish — Travel", spoken_dialect: "es-MX" }};
state.drills = [
  {{ id: "drl_1", title: "Café Order", category: "scenario", difficulty: "A2", prompt: "Order coffee.", focus_sounds: ["single_tap_r"] }},
];
state.activeDrill = state.drills[0];
state.troubleSpots = [
  {{ id: "ts_1", tag: "single_tap_r", label: "Single-tap R", category: "consonant", hit_count: 3, resolved: false, last_tip: "Tap once." }},
  {{ id: "ts_2", tag: "pure_vowels", label: "Pure vowels", category: "vowel", hit_count: 2, resolved: true, last_tip: "Keep crisp." }},
];
state.attempts = [];
renderSpeakTab();

const drillItem = document.getElementById("drills-list").children[0];
if (drillItem.children.some((c) => String(c.className).includes("tb-card-actions"))) {{
  throw new Error("Single-action Speaking Drills must remain untouched without .tb-card-actions");
}}
const troubleCards = document.getElementById("trouble-spots-list").children;
if (troubleCards.length !== 2) throw new Error("Expected 2 trouble cards");
const openBar = troubleCards[0].children.find((c) => String(c.className).includes("tb-card-actions"));
const resolvedBar = troubleCards[1].children.find((c) => String(c.className).includes("tb-card-actions"));
if (!openBar || !resolvedBar) throw new Error("Expected flush .tb-card-actions on trouble cards");
if (openBar.children.map((b) => b.textContent).join("|") !== "Remember|Resolved") {{
  throw new Error("Unexpected open trouble actions: " + openBar.children.map((b) => b.textContent).join("|"));
}}
if (openBar.children.map((b) => b.dataset.icon).join("|") !== "memory|check") {{
  throw new Error("Unexpected open trouble icons: " + openBar.children.map((b) => b.dataset.icon).join("|"));
}}
if (resolvedBar.children.map((b) => b.textContent).join("|") !== "Remember|Reopen") {{
  throw new Error("Unexpected resolved trouble actions: " + resolvedBar.children.map((b) => b.textContent).join("|"));
}}
if (resolvedBar.children.map((b) => b.dataset.icon).join("|") !== "memory|undo") {{
  throw new Error("Unexpected resolved trouble icons: " + resolvedBar.children.map((b) => b.dataset.icon).join("|"));
}}
if ([...openBar.children, ...resolvedBar.children].some((b) => String(b.className).includes("tb-card-act-more"))) {{
  throw new Error("Trouble spot cards with <=2 actions must not render overflow menu");
}}
console.log("SPEAK_LOOP_OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Speak loop Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "SPEAK_LOOP_OK" in proc.stdout


def test_round2_language_watch_cards_and_speak_empty_state() -> None:
    """Round 2 #25 & #27: compact Watch fallback strip, full-width 2-button Watch footer, single <main>, Speak empty CTA, no raw YOUTUBE_API_KEY, deduped Shortcuts."""
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    watch_js = (static_dir / "js" / "views" / "watch.js").read_text(encoding="utf-8")

    # Finding #27: Single <main>, no raw YOUTUBE_API_KEY in user-facing UI, deduped Toggle AI Tutor shortcut
    assert '<section id="auth-view" class="auth-gate auth-view" hidden>' in html
    assert html.count("<main") == 1
    assert "YOUTUBE_API_KEY" not in html
    assert "YOUTUBE_API_KEY" not in watch_js
    assert app_js.count("Toggle AI Tutor") == 1
    assert 'id="speak-empty-profile-card"' in html
    assert "Create Language Profile" in html

    # Finding #25: Compact fallback strip & full-width 2-button desktop Watch card footer
    assert ".video-thumb-btn.is-fallback" in css
    assert ".video-card > .tb-card-actions > .tb-card-act" in css
    assert ".video-card > .tb-card-actions > .tb-card-act:last-child" in css
    assert "video-thumb-title" not in watch_js

    watch_url = (static_dir / "js" / "views" / "watch.js").as_uri()
    speak_url = (static_dir / "js" / "views" / "speak.js").as_uri()
    state_url = (static_dir / "js" / "state.js").as_uri()

    script = f"""
import assert from "node:assert/strict";
import module from "node:module";

const mockToolboxUi = `
export function createQueryEpoch() {{
  let seq = 0;
  return {{ next() {{ const id = ++seq; return {{ isCurrent: () => id === seq, signal: undefined }}; }} }};
}}
export function createCardActions({{ primary = [], ariaLabel = "Card actions" }} = {{}}) {{
  const bar = globalThis.document.createElement("div");
  bar.className = "tb-card-actions";
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", ariaLabel);
  for (const act of primary) {{
    if (!act || act.hidden) continue;
    const btn = globalThis.document.createElement("button");
    btn.className = "tb-card-act" + (act.variant ? " is-" + act.variant : "");
    btn.textContent = act.label;
    bar.append(btn);
  }}
  return bar;
}}
export function preserveViewportState(_s, fn) {{ fn?.(); }}
export function scrollIntoViewSafe() {{}}
export function openRememberDialog() {{}}
export function showToast() {{}}
export function showUndoToast() {{}}
export function swapPanel(_r, fn) {{ fn?.(); }}
export function tbIcon(name) {{ const s = globalThis.document.createElement("span"); s.dataset.icon = name; return s; }}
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

class FakeEl {{
  constructor(tag, id = "") {{
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.className = "";
    this.hidden = false;
    this.textContent = "";
    this.children = [];
    this.dataset = {{}};
    this.style = {{}};
    this.attrs = new Map();
    this.classList = {{
      _set: new Set(),
      add(c) {{ this._set.add(c); }},
      remove(c) {{ this._set.delete(c); }},
      contains(c) {{ return this._set.has(c); }},
      toggle(c, f) {{ if (f) this._set.add(c); else this._set.delete(c); }},
    }};
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); }}
  getAttribute(k) {{ return this.attrs.get(k) ?? null; }}
  append(...nodes) {{ for (const n of nodes) this.children.push(n); }}
  replaceChildren(...nodes) {{ this.children = [...nodes]; }}
  addEventListener() {{}}
  querySelector() {{ return null; }}
  querySelectorAll() {{ return []; }}
  get childElementCount() {{ return this.children.length; }}
  allText() {{
    return [this.textContent, ...this.children.map((c) => (typeof c.allText === "function" ? c.allText() : ""))].filter(Boolean).join(" ");
  }}
}}

const byId = new Map();
for (const id of [
  "video-curate-row", "watch-mobile-triggers", "watch-curate-hint", "video-curate-chips",
  "watch-mobile-curate-chips", "video-count-meta", "video-grid",
  "panel-speak", "speak-empty-profile-card", "speak-stage-card", "speak-columns-grid",
  "speak-prompt-box", "speak-free-inputs", "speak-model-normal-btn", "speak-model-slow-btn",
  "speak-stage-title", "speak-trajectory-wrap", "speak-trajectory-badge", "speak-hear-first-btn",
  "speak-first-expired-note", "speak-drill-filter-btn", "speak-drill-filter-label",
  "drills-list", "trouble-spots-list", "speak-trouble-hint", "recent-attempts-list",
]) {{
  byId.set(id, new FakeEl("div", id));
}}

globalThis.document = {{
  getElementById: (id) => byId.get(id) ?? null,
  createElement: (tag) => new FakeEl(tag),
  querySelector: () => null,
  querySelectorAll: () => [],
}};
globalThis.window = {{ setTimeout: () => 1, clearTimeout: () => {{}} }};

const {{ renderWatchTab }} = await import({json.dumps(watch_url)});
const {{ renderSpeakTab }} = await import({json.dumps(speak_url)});
const {{ state }} = await import({json.dumps(state_url)});

// Watch card with synthetic youtube_id renders compact strip without repeating title or channel
state.videos = [
  {{
    id: "vid_1",
    youtube_id: "sample_vid_01",
    title: "Street Tacos in Oaxaca",
    channel: "Cocina Viva",
    dialect_tag: "es-MX",
    topic_tag: "Food",
    duration_sec: 195,
    breakdown: {{ key_phrases: [{{ phrase: "Hola" }}] }},
  }},
];
renderWatchTab();
const card = byId.get("video-grid").children[0];
const thumbBtn = card.children[0];
assert.equal(thumbBtn.classList.contains("is-fallback"), true);
const fallbackText = thumbBtn.allText();
assert.ok(fallbackText.includes("es-MX · Food"));
assert.ok(fallbackText.includes("3:15"));
assert.equal(fallbackText.includes("Street Tacos in Oaxaca"), false, "Fallback strip must not repeat full video title");
assert.equal(fallbackText.includes("Cocina Viva"), false, "Fallback strip must not repeat channel name");

// Speak tab with 0 profiles shows empty-state CTA card and hides bare sections
state.profile = null;
state.profiles = [];
renderSpeakTab();
assert.equal(byId.get("speak-empty-profile-card").hidden, false);
assert.equal(byId.get("speak-stage-card").hidden, true);
assert.equal(byId.get("speak-columns-grid").hidden, true);

// Once a profile exists, Speak tab shows stage + columns and hides empty-state card
state.profile = {{ id: "p1", name: "Spanish", spoken_dialect: "es-MX" }};
state.profiles = [state.profile];
state.drills = [];
state.troubleSpots = [];
state.attempts = [];
renderSpeakTab();
assert.equal(byId.get("speak-empty-profile-card").hidden, true);
assert.equal(byId.get("speak-stage-card").hidden, false);
assert.equal(byId.get("speak-columns-grid").hidden, false);
console.log("ROUND2_LANGUAGE_OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Round 2 language Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "ROUND2_LANGUAGE_OK" in proc.stdout

