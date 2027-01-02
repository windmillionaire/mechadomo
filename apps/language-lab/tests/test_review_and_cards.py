"""Memory bridge integration, multi-profile management, drill extraction, and 3-tab UI tests."""

from __future__ import annotations

import re
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

import app.extractor as ext_mod
from app.main import create_language_app
from app.routes.deps import convert_language_card_for_memory
from tests.conftest import (
    FakeAudioCoach,
    FakeMemoryBridge,
    FakeRunner,
    FakeTTS,
    FakeYouTube,
    make_settings,
    signed_in_client,
)
from toolbox_core.gemini_extract import ExtractionError


def test_retired_local_srs_routes_return_404_and_memory_proxy_works(tmp_path: Path) -> None:
    """Retired local review/card routes return 404 while /api/memory/* proxies to Memory."""
    client, _, _ = signed_in_client(tmp_path)

    for method, path in (
        ("GET", "/api/review/queue"),
        ("POST", "/api/review/grade"),
        ("POST", "/api/review/undo"),
        ("POST", "/api/review/sync"),
        ("GET", "/api/cards"),
        ("POST", "/api/cards"),
        ("POST", "/api/cards/import"),
        ("POST", "/api/cards/extract"),
        ("PATCH", "/api/cards/crd_1"),
        ("DELETE", "/api/cards/crd_1"),
        ("GET", "/api/tts/card/crd_1"),
    ):
        resp = client.request(method, path)
        assert resp.status_code == 404, f"Expected 404 on retired {method} {path}, got {resp.status_code}"

    status = client.get("/api/memory/status").json()
    assert status["configured"] is True
    assert status["memory_origin"] == "https://memory.example.com"

    created = client.post(
        "/api/memory/cards",
        json={
            "deck": "Spanish — Travel",
            "card_type": "basic",
            "front": "Ask for the bill",
            "back": "La cuenta, por favor.",
            "tts_dialect": "es-MX",
        },
    )
    assert created.status_code == 200
    card = created.json()["card"]
    assert card["source_app"] == "language"
    assert card["deck"] == "Spanish — Travel"

    refs = client.get("/api/memory/refs").json()["cards"]
    assert any(c["id"] == card["id"] for c in refs)


def test_convert_language_card_for_memory_formats_listen_cloze_watch_and_speak() -> None:
    prof = {
        "id": "prof_es",
        "name": "Spanish — B1 Barcelona",
        "spoken_dialect": "es-MX",
        "listening_dialect": "es-ES",
    }

    listen_card = convert_language_card_for_memory(
        {
            "deck": "Spain Ear & Vocab Swaps",
            "card_type": "listen",
            "front": "A local asks: «¿Queréis bolsa?» — What did they say?",
            "back": "Do you all want a bag?",
            "example": "No hace falta bolsa.",
        },
        prof=prof,
        language_origin="https://language.example.com",
    )
    assert listen_card["card_type"] == "basic"
    assert listen_card["audio_first"] is True
    assert listen_card["audio_text"] == "¿Queréis bolsa?"
    assert listen_card["tts_dialect"] == "es-ES"
    assert "Spain Ear & Vocab Swaps" in listen_card["tags"]
    assert "listen" in listen_card["tags"]

    cloze_card = convert_language_card_for_memory(
        {
            "deck": "Grammar",
            "card_type": "cloze",
            "front": "¿Qué nos recomiendas {{c1::para}} picar?",
            "back": "para",
        },
        prof=prof,
        language_origin="https://language.example.com",
    )
    assert cloze_card["card_type"] == "cloze"
    assert cloze_card["audio_first"] is False

    watch_card = convert_language_card_for_memory(
        {
            "deck": "YouTube Immersion",
            "card_type": "speak",
            "front": "Get me a beer",
            "back": "Ponme una caña",
            "video_id": "dQw4w9WgXcQ",
            "clip_start_sec": 42,
            "clip_end_sec": 47,
        },
        prof=prof,
        language_origin="https://language.example.com",
    )
    assert "#tab=watch&profile=prof_es&video=dQw4w9WgXcQ&start=42&end=47" in watch_card["source_url"]

    speak_card = convert_language_card_for_memory(
        {
            "deck": "Cafés",
            "card_type": "speak",
            "front": "Order coffee",
            "back": "Un café con hielo",
        },
        prof=prof,
        language_origin="https://language.example.com",
    )
    assert "#tab=speak&profile=prof_es&phrase=" in speak_card["source_url"]


def test_multimodal_drills_extract_endpoint(tmp_path: Path, monkeypatch) -> None:
    client, _, _ = signed_in_client(tmp_path)
    captured_calls: list[dict[str, Any]] = []

    def _fake_extract_drill(**kwargs: Any) -> dict[str, Any]:
        captured_calls.append(kwargs)
        if not str(kwargs.get("text") or "").strip() and not kwargs.get("media_bytes"):
            raise ExtractionError("Provide text or an image/PDF to extract.", status_code=400)
        return {
            "title": "Ordering Vermut in Gràcia",
            "category": "scenario",
            "cefr_level": "B1",
            "instructions": "Greet the bartender and order two glasses of house vermut with olives.",
            "reference_phrase": "Hola, ¿nos pones dos vermuts de la casa con aceitunas, por favor?",
            "focus_sounds": ["Single-tap R", "pure_vowels", "single_tap_r"],
        }

    monkeypatch.setattr(ext_mod, "extract_structured_json", _fake_extract_drill)

    r_drill = client.post(
        "/api/drills/extract",
        data={"text": "Ordering vermut in Gràcia"},
        files={"file": ("cafe.jpg", b"\xff\xd8\xff\xe0fake-jpeg", "image/jpeg")},
    )
    assert r_drill.status_code == 200
    drill_body = r_drill.json()
    assert drill_body["ok"] is True
    assert drill_body["title"] == "Ordering Vermut in Gràcia"
    assert drill_body["category"] == "scenario"
    assert drill_body["cefr_level"] == "B1"
    assert "vermut" in drill_body["instructions"].lower()
    assert drill_body["focus_sounds"] == ["single_tap_r", "pure_vowels"]
    assert captured_calls[-1]["mime_type"] == "image/jpeg"

    assert client.post("/api/drills/extract", data={}).status_code == 400

    # Missing GEMINI_API_KEY propagates 503 cleanly through real extract_structured_json
    monkeypatch.undo()
    no_key_settings = replace(make_settings(tmp_path / "nokey"), gemini_api_key="")
    no_key_client = TestClient(
        create_language_app(
            no_key_settings,
            audio_coach=FakeAudioCoach(no_key_settings),
            tts_client=FakeTTS(no_key_settings),
            youtube_curator=FakeYouTube(no_key_settings),
            runner=FakeRunner(),  # type: ignore[arg-type]
            memory_client=FakeMemoryBridge(),
        )
    )
    assert no_key_client.post("/api/auth/dev").status_code == 200
    r_bad_mime = no_key_client.post(
        "/api/drills/extract",
        files={"file": ("notes.txt", b"plain text", "text/plain")},
    )
    assert r_bad_mime.status_code == 503
    r_bad_mime_keyed = client.post(
        "/api/drills/extract",
        files={"file": ("notes.txt", b"plain text", "text/plain")},
    )
    assert r_bad_mime_keyed.status_code == 400
    assert client.post("/api/drills/extract", data={"text": "   "}).status_code == 400


def test_multi_profile_management_and_memory_deck_sync(tmp_path: Path) -> None:
    """Multiple profiles overlay Memory card/due counts, sync deck limits/dialects, and keep Memory cards on delete."""
    settings = make_settings(tmp_path)
    mem = FakeMemoryBridge()
    app = create_language_app(
        settings,
        audio_coach=FakeAudioCoach(settings),
        tts_client=FakeTTS(settings),
        youtube_curator=FakeYouTube(settings),
        runner=FakeRunner(),  # type: ignore[arg-type]
        memory_client=mem,
    )
    client = TestClient(app)
    assert client.post("/api/auth/dev").status_code == 200

    # 1. Initial Spanish profile comes enriched with Memory card & due stats and is_active=True
    p0 = client.get("/api/profiles").json()
    assert len(p0["profiles"]) == 1
    es_prof = p0["profiles"][0]
    assert es_prof["is_active"] is True
    assert es_prof["card_count"] >= 15
    assert es_prof["due_count"] >= 15
    assert es_prof["memory_origin"] == "https://memory.example.com"

    # 2. Add French with activate=False -> Spanish stays active, starter cards pushed to Memory
    fr_resp = client.post("/api/profiles", json={"preset_key": "french_travel", "activate": False})
    assert fr_resp.status_code == 200
    fr_body = fr_resp.json()
    fr_prof = fr_body["profile"]
    assert fr_prof["target_lang"] == "fr"
    assert fr_prof["is_active"] is False
    assert fr_prof["card_count"] >= 10
    assert fr_body["active_profile"]["id"] == es_prof["id"]
    assert len(fr_body["profiles"]) == 2

    # 3. Add custom German profile -> derives target_lang='de' & listening='de-DE', 0 starter cards
    de_resp = client.post(
        "/api/profiles",
        json={
            "preset_key": "custom",
            "name": "German — Munich",
            "spoken_dialect": "de-DE",
            "cefr_level": "B1",
            "activate": False,
        },
    )
    assert de_resp.status_code == 200
    de_prof = de_resp.json()["profile"]
    assert de_prof["target_lang"] == "de"
    assert de_prof["listening_dialect"] == "de-DE"
    assert de_prof["card_count"] == 0

    # 4. Updating daily_new_limit or spoken_dialect syncs deck settings to Memory
    patched = client.patch(
        f"/api/profiles/{fr_prof['id']}",
        json={"daily_new_limit": 18, "spoken_dialect": "fr-FR"},
    ).json()
    assert patched["profile"]["daily_new_limit"] == 18
    assert any(
        u["name"] == fr_prof["name"] and u["daily_new_limit"] == 18 and u["tts_dialect"] == "fr-FR"
        for u in mem.updated_decks
    )

    # 5. Placement evaluation syncs recommended_daily_new to Memory deck
    pl_eval = client.post(
        "/api/placement/evaluate",
        json={
            "profile_id": fr_prof["id"],
            "responses": [{"id": "p1", "prompt": "Order coffee", "answer": "Un café, s'il vous plaît."}],
        },
    ).json()
    assert pl_eval["profile"]["cefr_level"] == "B1"
    assert any(u["name"] == fr_prof["name"] and u["daily_new_limit"] == 14 for u in mem.updated_decks)

    # Unknown profile_id fails cleanly with 404
    assert client.get("/api/export?format=json&profile_id=prof_missing").status_code == 404
    assert client.get("/api/placement/items?profile_id=prof_missing").status_code == 404

    # 6. Deleting a profile leaves cards already saved in Memory intact
    fr_cards_before = len(mem.list_source_cards("learner@example.com", source_app="language", source_id=fr_prof["id"]))
    assert fr_cards_before >= 10
    del_de = client.delete(f"/api/profiles/{de_prof['id']}").json()
    assert del_de["ok"] is True
    del_es = client.delete(f"/api/profiles/{es_prof['id']}").json()
    assert del_es["ok"] is True
    assert del_es["active_profile"]["id"] == fr_prof["id"]
    assert client.delete(f"/api/profiles/{fr_prof['id']}").status_code == 400
    assert len(mem.list_source_cards("learner@example.com", source_app="language", source_id=fr_prof["id"])) == fr_cards_before


def test_three_tab_markup_and_profile_memory_links() -> None:
    """Verify exact Speak / Watch / Profile tabs, Memory topbar link, and retired Review removal."""
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    profile_js = (static_dir / "js" / "views" / "profile.js").read_text(encoding="utf-8")

    # Primary tabs are strictly Speak / Watch / Profile
    for tab_id, label in (
        ('id="tab-speak"', "<span>Speak</span>"),
        ('id="tab-watch"', "<span>Watch</span>"),
        ('id="tab-profile"', "<span>Profile</span>"),
    ):
        assert tab_id in html and label in html

    # Review tab, local card modal, print sheet, and offline pill are gone
    for retired in (
        'id="tab-review"',
        'id="panel-review"',
        'id="card-dialog"',
        'id="print-sheet-dialog"',
        'id="offline-pill"',
    ):
        assert retired not in html

    assert 'id="open-memory-link"' in html
    assert 'id="workspace-profile-bar"' in html
    assert 'id="profiles-table-body"' in html
    assert "Open in Memory" in profile_js
    assert "#tab=review&deck=" in profile_js
    assert ".tabs-bar {" in css
    assert "border-inline-start: 3px" not in css
    assert ".speak-drills-card" in css and ".speak-log-card" in css


def test_placement_diagnostic_persistence_and_editable_profile_interests(tmp_path: Path) -> None:
    """Placement diagnostic report, editable interests & workspace switcher render cleanly in profile.js/dialogs.js."""
    client, _, _ = signed_in_client(tmp_path)
    active = client.get("/api/profiles").json()["active_profile"]

    patched = client.patch(
        f"/api/profiles/{active['id']}",
        json={"interests": ["architecture", "indie cinema", "bakery mornings"]},
    )
    assert patched.status_code == 200
    assert patched.json()["profile"]["interests"] == ["architecture", "indie cinema", "bakery mornings"]

    vids_data = client.get(f"/api/videos?profile_id={active['id']}").json()
    topics = [q["topic"].lower() for q in vids_data["suggested_queries"]]
    assert "architecture" in topics
    assert "indie cinema" in topics

    pl = client.post(
        "/api/placement/evaluate",
        json={
            "profile_id": active["id"],
            "responses": [{"id": "p1", "prompt": "Order coffee", "answer": "Un café con leche, por favor."}],
        },
    )
    assert pl.status_code == 200
    placement = pl.json()["placement"]
    assert placement["cefr_level"] == "B1"
    assert placement["recommended_daily_new"] == 14

    boot_prof = client.get("/api/bootstrap").json()["profile"]
    assert boot_prof["placement"]["cefr_level"] == "B1"
    assert boot_prof["placement"]["recommended_daily_new"] == 14

    # HTML autofill suppression + placeholder length on #profile-interests-input
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    m = re.search(r'<input\b[^>]*id="profile-interests-input"[^>]*>', html)
    assert m is not None
    tag_html = m.group(0)
    for attr in (
        'autocomplete="off"',
        'data-1p-ignore="true"',
        'data-lpignore="true"',
        'data-bwignore="true"',
        'data-form-type="other"',
    ):
        assert attr in tag_html
    ph = re.search(r'placeholder="([^"]+)"', tag_html)
    assert ph is not None and len(ph.group(1)) <= 30

    profile_url = (static_dir / "js" / "views" / "profile.js").as_uri()
    dialogs_url = (static_dir / "js" / "modals" / "dialogs.js").as_uri()
    state_url = (static_dir / "js" / "state.js").as_uri()

    script = f"""
import module from "node:module";

const mockToolboxUi = `
export function confirmDialog() {{ return Promise.resolve(true); }}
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
export function flushPendingUndoCommits() {{}}
export function preserveViewportState(_s, fn) {{ fn?.(); }}
export function showToast() {{}}
export function tbIcon() {{ return globalThis.document.createElement("span"); }}
export function attachAutofillPane() {{ return {{ open() {{}}, reset() {{}}, setMode() {{}}, setStatus() {{}}, runExtract() {{}} }}; }}
export function closeDialog() {{}}
export function disableAutofill(el) {{ return el; }}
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
    href: "",
    target: "",
    rel: "",
    dataset: {{}},
    style: {{}},
    children: [],
    get childElementCount() {{ return this.children.length; }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.get(k) ?? ""; }},
    addEventListener() {{}},
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    querySelector(sel) {{
      if (sel === "span") return this.children.find((c) => c.tagName === "SPAN") || null;
      return null;
    }},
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
  querySelector: () => null,
  querySelectorAll: () => [],
}};

const {{ state }} = await import({state_url!r});
const {{
  hasPlacementReport,
  renderPlacementReport,
  renderProfilesTab,
  renderWorkspaceProfileBar,
}} = await import({profile_url!r});
const {{ parseInterestsInput }} = await import({dialogs_url!r});

const parsed = parseInterestsInput("cafés, transit; Cafés\\ncinema ,  ");
if (JSON.stringify(parsed) !== JSON.stringify(["cafés", "transit", "cinema"])) {{
  throw new Error("parseInterestsInput failed");
}}
if (hasPlacementReport({{}}) !== false) throw new Error("Empty placement should return false");

const samplePlacement = {{
  cefr_level: "B1",
  summary: "Ready for everyday conversation.",
  strengths: ["Clear vowels", "Solid café vocabulary"],
  focus_areas: ["Single-tap R", "Listening speed"],
  recommended_daily_new: 14,
  evaluated_at: "2026-12-31T03:00:00Z",
}};
state.memoryEnabled = true;
state.memoryOrigin = "https://memory.example.com";
const p1 = {{
  id: "prof_1",
  name: "Spanish — Travel",
  target_lang: "es",
  spoken_dialect: "es-MX",
  listening_dialect: "es-ES",
  cefr_level: "B1",
  daily_new_limit: 14,
  due_count: 5,
  card_count: 18,
  notes: "Focus on clarity.",
  interests: ["architecture", "indie cinema"],
  placement: samplePlacement,
  is_active: true,
}};
const p2 = {{
  id: "prof_2",
  name: "French — Paris",
  target_lang: "fr",
  spoken_dialect: "fr-FR",
  listening_dialect: "fr-FR",
  cefr_level: "A2",
  daily_new_limit: 10,
  due_count: 3,
  card_count: 12,
  notes: "",
  interests: [],
  placement: {{}},
  is_active: false,
}};
state.profile = p1;
state.profiles = [p1, p2];

// Workspace profile bar shows on Speak & Watch when 2+ profiles exist, hides on Profile tab
for (const tab of ["speak", "watch"]) {{
  state.activeTab = tab;
  renderWorkspaceProfileBar();
  if (document.getElementById("workspace-profile-bar").hidden !== false) {{
    throw new Error("Expected #workspace-profile-bar visible on tab " + tab);
  }}
}}
state.activeTab = "profile";
renderWorkspaceProfileBar();
if (document.getElementById("workspace-profile-bar").hidden !== true) {{
  throw new Error("Expected #workspace-profile-bar hidden on profile tab");
}}

renderProfilesTab();
function allText(node) {{
  return [node.textContent || "", ...(node.children || []).map(allText)].join(" ");
}}
const tbodyText = allText(document.getElementById("profiles-table-body"));
if (!tbodyText.includes("Open in Memory") || !tbodyText.includes("18 cards")) {{
  throw new Error("Expected Memory deck link in profiles table, got: " + tbodyText);
}}
const profileRows = document.getElementById("profiles-table-body").children;
if (profileRows.length !== 2) throw new Error("Expected 2 profile rows");
const activeDeckCell = profileRows[0].children[2].children[0];
const activeDeckLink = activeDeckCell.children.find((c) => c.tagName === "A");
if (!activeDeckLink || !String(activeDeckLink.className).includes("profile-deck-link")) {{
  throw new Error("Expected inline .profile-deck-link anchor in Deck cell");
}}
if (/\bbtn\b|\bbtn-primary\b|\bbtn-secondary\b/.test(String(activeDeckLink.className))) {{
  throw new Error("Profile Memory link must be a compact inline link, not a full .btn: " + activeDeckLink.className);
}}
const activeRowAct = profileRows[0].children[4].children[0];
const inactiveRowAct = profileRows[1].children[4].children[0];
if (!String(activeRowAct.className).includes("tb-card-actions") || !String(inactiveRowAct.className).includes("tb-card-actions")) {{
  throw new Error("Expected .tb-card-actions on profile rows");
}}
if (activeRowAct.children.map((b) => b.textContent).join("|") !== "Edit|Delete") {{
  throw new Error("Unexpected active profile row actions: " + activeRowAct.children.map((b) => b.textContent).join("|"));
}}
if (inactiveRowAct.children.map((b) => b.textContent).join("|") !== "Set Active|Edit|Delete") {{
  throw new Error("Unexpected inactive profile row actions: " + inactiveRowAct.children.map((b) => b.textContent).join("|"));
}}
if (inactiveRowAct.children.map((b) => b.dataset.icon).join("|") !== "check|edit|trash") {{
  throw new Error("Unexpected inactive profile icons: " + inactiveRowAct.children.map((b) => b.dataset.icon).join("|"));
}}
if ([...activeRowAct.children, ...inactiveRowAct.children].some((b) => String(b.className).includes("tb-card-act-more"))) {{
  throw new Error("Profile rows with <=3 actions must not render overflow menu");
}}
const reportText = allText(document.getElementById("profile-placement-report"));
if (!reportText.includes("Calibrated Level: B1") || !reportText.includes("Recommended: 14 new / day")) {{
  throw new Error("Missing placement report text");
}}
console.log("PROFILE_MEMORY_OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Profile/Memory Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "PROFILE_MEMORY_OK" in proc.stdout


def test_placement_items_honest_written_prompts_and_stripped_answers(tmp_path: Path) -> None:
    """Placement Check uses honest written prompts and strips target/expected answers."""
    client, _, _ = signed_in_client(tmp_path)

    es_resp = client.get("/api/placement/items")
    assert es_resp.status_code == 200
    es_items = es_resp.json()["items"]
    assert len(es_items) == 5
    by_id = {item["id"]: item for item in es_items}
    for pid in ("p1", "p2", "p3"):
        assert by_id[pid]["kind"] == "write"
        assert by_id[pid]["prompt"].startswith("Write how you would say in Spanish:")
        assert "say out loud" not in by_id[pid]["prompt"].lower()
    for item in es_items:
        assert "target" not in item
        assert "expected" not in item

    fr_prof = client.post(
        "/api/profiles",
        json={"preset_key": "french_travel", "activate": False},
    ).json()["profile"]
    fr_items = client.get(f"/api/placement/items?profile_id={fr_prof['id']}").json()["items"]
    assert len(fr_items) >= 3
    for item in fr_items:
        assert "target" not in item
        assert "expected" not in item
