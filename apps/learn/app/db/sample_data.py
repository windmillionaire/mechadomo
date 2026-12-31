"""Curated scenario seeders and clean reset for Learn Sample Workspace."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import Request

from app.config import Settings
from app.db import Database
from app.db.schema import new_id
from toolbox_core.proposals import normalize_proposal
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider

LEARN_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Atlas, lessons & flashcards",
        description=(
            "Multi-domain Topic Atlas with branched lessons, an interactive HTML artifact, "
            "quizzes, FSRS flashcards, Reading & Watch Shelf, and a pending AI Guide proposal"
        ),
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Student near budget cap",
        description="Atlas, lessons & flashcards plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Clean blank workspace for reviewing first-topic onboarding and empty states",
        default_role="member",
    ),
)

_LAGRANGE_SVG = (
    '<svg viewBox="0 0 360 150" xmlns="http://www.w3.org/2000/svg" role="img" '
    'aria-label="Sun-Earth Lagrange points L1 through L5">'
    '<rect x="0" y="0" width="360" height="150" rx="10" fill="none"/>'
    '<circle cx="90" cy="75" r="22" fill="#d97706" opacity="0.85"/>'
    '<text x="90" y="114" text-anchor="middle" font-size="11" fill="currentColor">Sun</text>'
    '<circle cx="240" cy="75" r="10" fill="#2563eb"/>'
    '<text x="240" y="102" text-anchor="middle" font-size="11" fill="currentColor">Earth</text>'
    '<line x1="25" y1="75" x2="335" y2="75" stroke="currentColor" stroke-dasharray="3 3" opacity="0.35"/>'
    '<circle cx="195" cy="75" r="4" fill="#10b981"/>'
    '<text x="195" y="64" text-anchor="middle" font-size="10" fill="currentColor">L1</text>'
    '<circle cx="285" cy="75" r="4" fill="#10b981"/>'
    '<text x="285" y="64" text-anchor="middle" font-size="10" fill="currentColor">L2 (JWST)</text>'
    '<circle cx="38" cy="75" r="4" fill="#6b7280"/>'
    '<text x="38" y="64" text-anchor="middle" font-size="10" fill="currentColor">L3</text>'
    '<circle cx="165" cy="24" r="4" fill="#8b5cf6"/>'
    '<text x="165" y="16" text-anchor="middle" font-size="10" fill="currentColor">L4</text>'
    '<circle cx="165" cy="126" r="4" fill="#8b5cf6"/>'
    '<text x="165" y="142" text-anchor="middle" font-size="10" fill="currentColor">L5</text>'
    "</svg>"
)

_L2_ARTIFACT_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>L2 Halo Orbit Explorer</title>
<style>
  :root { color-scheme: light dark; font-family: system-ui, -apple-system, sans-serif; }
  body { margin: 0; padding: 16px; background: Canvas; color: CanvasText; }
  .card { max-width: 560px; margin: 0 auto; border: 1px solid color-mix(in srgb, CanvasText 18%, transparent); border-radius: 12px; padding: 16px; }
  h1 { font-size: 1.05rem; margin: 0 0 6px; }
  p { font-size: 0.9rem; opacity: 0.85; margin: 0 0 12px; line-height: 1.45; }
  .row { display: flex; align-items: center; gap: 10px; margin: 10px 0; }
  input[type="range"] { flex: 1; }
  .readout { font-size: 0.85rem; padding: 8px 10px; border-radius: 8px; background: color-mix(in srgb, CanvasText 8%, transparent); }
  svg { width: 100%; height: auto; display: block; margin: 8px 0; }
</style>
</head>
<body>
<div class="card">
  <h1>JWST Sunshield &amp; L2 Halo Orbit</h1>
  <p>Adjust halo orbit radius around L2 to see why JWST stays out of Earth's shadow while keeping its five-layer sunshield pointed toward the Sun and Earth.</p>
  <svg viewBox="0 0 340 130" aria-label="Sun-Earth-L2 halo orbit diagram">
    <circle cx="48" cy="65" r="20" fill="#d97706" />
    <circle cx="170" cy="65" r="9" fill="#2563eb" />
    <line x1="68" y1="65" x2="295" y2="65" stroke="currentColor" stroke-dasharray="3 3" opacity="0.35" />
    <ellipse id="halo" cx="255" cy="65" rx="18" ry="34" fill="none" stroke="#10b981" stroke-width="2" />
    <circle id="jwst" cx="255" cy="31" r="5" fill="#10b981" />
    <text x="48" y="102" text-anchor="middle" font-size="10" fill="currentColor">Sun</text>
    <text x="170" y="92" text-anchor="middle" font-size="10" fill="currentColor">Earth</text>
    <text x="255" y="114" text-anchor="middle" font-size="10" fill="currentColor">L2 (1.5M km)</text>
  </svg>
  <div class="row">
    <label for="radius">Halo radius</label>
    <input id="radius" type="range" min="15" max="46" value="34" autocomplete="off" data-1p-ignore="true" data-lpignore="true" data-bwignore="true" data-form-type="other" />
    <span id="km">500,000 km</span>
  </div>
  <div class="readout" id="summary">Clear of Earth's umbra — continuous solar power and passive 40 K cooling.</div>
</div>
<script>
  const slider = document.getElementById("radius");
  const halo = document.getElementById("halo");
  const jwst = document.getElementById("jwst");
  const km = document.getElementById("km");
  const summary = document.getElementById("summary");
  function sync() {
    const ry = Number(slider.value);
    const distKm = Math.round((ry / 34) * 500000);
    halo.setAttribute("ry", String(ry));
    jwst.setAttribute("cy", String(65 - ry));
    km.textContent = distKm.toLocaleString() + " km";
    const status = ry < 22
      ? "Too tight — risks passing into Earth's eclipse shadow and losing solar power."
      : "Clear of Earth's umbra — continuous solar power and passive 40 K cooling.";
    summary.textContent = status;
    window.parent.postMessage({ type: "learn:context", summary: `L2 halo radius ${distKm.toLocaleString()} km: ${status}` }, "*");
  }
  slider.addEventListener("input", sync);
  sync();
</script>
</body>
</html>
"""


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def reset_learn_sample(db: Database, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all lessons, flashcards, reviews, shelf, recommendations, shares, threads, usage, and files."""
    uid = str(user["id"])
    email = str(user.get("email") or "").strip().lower()
    removed: dict[str, int] = {}
    with db.transaction() as conn:
        for table, col in (
            ("lesson_shares", "owner_user_id"),
            ("lesson_share_accepts", "user_id"),
            ("lessons", "user_id"),
            ("flashcards", "user_id"),
            ("shelf_items", "user_id"),
            ("recommendation_batches", "user_id"),
            ("advisor_threads", "user_id"),
            ("usage_events", "user_id"),
            ("user_preferences", "user_id"),
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (uid,))
            removed[table] = cur.rowcount
        if email:
            conn.execute(
                "DELETE FROM lesson_share_recipients WHERE recipient_email = ?",
                (email,),
            )
    ws_parent = cfg.users_dir / uid
    if ws_parent.is_dir():
        shutil.rmtree(ws_parent, ignore_errors=True)
    return removed


def has_learn_sample_data(db: Database, user: dict[str, Any]) -> bool:
    uid = str(user["id"])
    with db.connect() as conn:
        for table in ("lessons", "flashcards", "shelf_items", "advisor_threads"):
            row = conn.execute(
                f"SELECT 1 FROM {table} WHERE user_id = ? LIMIT 1",
                (uid,),
            ).fetchone()
            if row is not None:
                return True
    return False


def _set_card_fsrs(
    db: Database,
    uid: str,
    card_id: str,
    *,
    state: str,
    stability: float,
    difficulty: float,
    reps: int,
    lapses: int,
    interval_days: float,
    due_dt: datetime,
    last_reviewed_dt: datetime | None,
) -> None:
    last_iso = _iso_utc(last_reviewed_dt) if last_reviewed_dt is not None else ""
    with db.connect() as conn:
        conn.execute(
            """UPDATE flashcards
               SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                   interval_days = ?, due_at = ?, last_reviewed_at = ?
               WHERE id = ? AND user_id = ?""",
            (
                state,
                stability,
                difficulty,
                reps,
                lapses,
                interval_days,
                _iso_utc(due_dt),
                last_iso,
                card_id,
                uid,
            ),
        )


def _insert_review_log(
    db: Database,
    uid: str,
    card_id: str,
    *,
    grade: int,
    elapsed_ms: int,
    interval_days: float,
    reviewed_dt: datetime,
) -> None:
    iso = _iso_utc(reviewed_dt)
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO review_logs (
                id, client_review_id, card_id, user_id, grade, elapsed_ms,
                interval_days, prev_state_json, reviewed_at, created_at
            ) VALUES (?, '', ?, ?, ?, ?, ?, '', ?, ?)""",
            (new_id("rev"), card_id, uid, int(grade), int(elapsed_ms), float(interval_days), iso, iso),
        )


def _write_sample_artifact(lesson_dir: Path) -> None:
    art_dir = lesson_dir / "artifacts" / "l2-orbit-explorer"
    art_dir.mkdir(parents=True, exist_ok=True)
    (art_dir / "index.html").write_text(_L2_ARTIFACT_HTML, encoding="utf-8")
    (art_dir / "meta.json").write_text(
        json.dumps(
            {
                "title": "L2 Halo Orbit Explorer",
                "summary": "Interactive slider comparing JWST halo orbit radius against Earth's umbra.",
                "kind": "visualizer",
            },
            indent=2,
        ),
        encoding="utf-8",
    )


def _seed_rich_learn(db: Database, cfg: Settings, uid: str, now_utc: datetime) -> dict[str, int]:
    db.update_preferences(
        uid,
        fast_mode=False,
        pinned_domains=["science", "history", "economics"],
    )

    # 1. Completed Root Lesson: Physics & Cosmos — Lagrange Points
    lagrange = db.create_lesson(
        uid,
        domain_key="science",
        domain_name="Physics & Cosmos",
        title="Lagrange Points & Orbital Parking Spots",
        subtitle="Where gravitational pulls and orbital motion balance into five rotating equilibria",
        hook=(
            "A spacecraft parked 1.5 million km beyond Earth orbits the Sun at the exact same "
            "1-year period as Earth — even though Kepler's third law says farther orbits should move slower."
        ),
        connections=(
            "Links Newtonian three-body mechanics to modern astrophysics missions (JWST at L2, SOHO at L1) "
            "and Jupiter's Trojan asteroids trapped around L4 and L5."
        ),
        key_takeaways=[
            "At L2, Earth's extra inward gravity adds to the Sun's pull, speeding up the orbital period to match Earth's year.",
            "L1, L2, and L3 are saddle points requiring periodic station-keeping; L4 and L5 are naturally stable via the Coriolis force.",
            "Halo orbits keep spacecraft out of Earth's shadow while maintaining a steady antenna line to Earth.",
        ],
        threads=[
            {
                "title": "James Webb Space Telescope at L2",
                "domain_key": "science",
                "teaser": "Why a five-layer Kapton sunshield and a 500,000 km halo orbit make infrared astronomy possible.",
            },
            {
                "title": "Jupiter's Trojan Asteroids at L4 & L5",
                "domain_key": "science",
                "teaser": "Two ancient swarms orbiting 60° ahead and behind Jupiter for billions of years.",
            },
        ],
        sections=[
            {
                "heading": "Why Farther Orbits Usually Lag Behind",
                "body_md": (
                    "In a pure two-body system, a spacecraft orbiting 1% farther from the Sun than Earth feels weaker solar gravity "
                    "and drifts behind Earth every year. Adding Earth directly along the Sun–spacecraft line changes the balance: "
                    "Earth pulls inward in the **same direction** as the Sun, boosting centripetal acceleration just enough to keep pace."
                ),
                "svg_markup": _LAGRANGE_SVG,
                "svg_caption": "Relative geometry of the five Sun–Earth Lagrange points (not to scale).",
                "threads": [
                    {
                        "title": "Restricted Three-Body Problem",
                        "domain_key": "math",
                        "teaser": "How rotating reference frames turn a messy orbit into a topographic potential map.",
                    }
                ],
            },
            {
                "heading": "Saddles vs. Bowls: Stability of L1–L3 vs. L4–L5",
                "body_md": (
                    "In the co-rotating frame, the effective potential combines gravity with outward centrifugal force. "
                    "L1, L2, and L3 sit on **saddle ridges** — like balancing a marble on a Pringle chip — so probes drift away "
                    "over months without small thruster burns. L4 and L5 sit at potential maxima stabilized by the **Coriolis force** "
                    "whenever the primary-to-secondary mass ratio exceeds ~24.96."
                ),
            },
            {
                "heading": "Why Telescopes Love L2",
                "body_md": (
                    "At L2, the Sun, Earth, and Moon all stay roughly behind the spacecraft in the same direction. "
                    "That single geometry lets an infrared observatory block heat from all three bodies with one fixed sunshield "
                    "while keeping its cold mirror pointed into deep space."
                ),
            },
        ],
        depth_mode="deep",
        model_used="gemini-helium",
    )
    if lagrange.get("sections"):
        db.add_section_expansion(
            uid,
            lagrange["id"],
            lagrange["sections"][0]["id"],
            prompt_focus="Why doesn't JWST sit dead-center on L2?",
            title="Staying Out of Earth's Shadow",
            body_md=(
                "Sitting strictly at L2 would place JWST inside Earth's penumbra and cut solar-panel power. "
                "Looping around L2 in a wide **halo orbit** keeps the spacecraft continuously sunlit on its warm side "
                "while also avoiding radio interference directly behind Earth."
            ),
            model_used="gemini-helium",
        )
    lagrange_quiz = db.create_quiz(
        uid,
        lagrange["id"],
        questions=[
            {
                "id": "q1",
                "type": "mc",
                "prompt": "Why does an object at Sun–Earth L2 complete a solar orbit in 1 year despite being farther from the Sun than Earth?",
                "options": [
                    "Earth's gravity adds inward pull in the same direction as the Sun's gravity.",
                    "Solar radiation pressure pushes the spacecraft faster along its orbit.",
                    "Earth's gravity cancels out the Sun's gravity completely at L2.",
                    "Spacecraft at L2 orbit Earth rather than the Sun.",
                ],
                "correct_index": 0,
                "explanation": "At L2, Earth and the Sun both pull inward toward the Sun, supplying the extra centripetal acceleration needed to match Earth's angular speed.",
                "card_front": "Why does an object at L2 match Earth's 1-year orbital period?",
                "card_back": "Earth's inward gravity adds to the Sun's pull, supplying the extra centripetal force needed to orbit faster than Kepler's law alone allows.",
            },
            {
                "id": "q2",
                "type": "mc",
                "prompt": "Which Lagrange points are naturally stable without station-keeping thrusters?",
                "options": ["L1 and L2", "L4 and L5", "L2 and L3", "All five equally"],
                "correct_index": 1,
                "explanation": "The Coriolis force bends drifting objects around L4 and L5 into kidney-shaped tadpole orbits.",
                "card_front": "Which Lagrange points are naturally stable and why?",
                "card_back": "L4 and L5 — the Coriolis force deflects drifting bodies into bounded librating orbits around them.",
            },
        ],
        model_used="gemini-helium",
    )
    db.save_quiz_result(
        uid,
        lagrange_quiz["id"],
        answers={
            "q1": {"type": "mc", "chosen_index": 0, "correct_index": 0, "correct": True},
            "q2": {"type": "mc", "chosen_index": 1, "correct_index": 1, "correct": True},
        },
        score=2,
        total=2,
        complete=True,
    )
    db.mark_lesson_status(uid, lagrange["id"], "completed")

    # 2. Branched Child Lesson (In Progress / Reading): JWST at L2 + interactive HTML artifact + live in-progress quiz
    jwst = db.create_lesson(
        uid,
        domain_key="science",
        domain_name="Physics & Cosmos",
        title="James Webb Space Telescope at L2",
        subtitle="Passive cryogenic cooling, tennis-court sunshields, and station-keeping fuel budgets",
        hook=(
            "JWST's sunlit side bakes at 85 °C while its gold-coated mirrors just meters away chill to -233 °C — "
            "using five gossamer membranes thinner than a human hair."
        ),
        connections="Builds directly on Sun–Earth L2 geometry and blackbody infrared radiation.",
        key_takeaways=[
            "Each Kapton sunshield layer radiates heat sideways into vacuum, dropping temperature step by step across five gaps.",
            "Station-keeping burns occur roughly every 21 days to stay on the L2 saddle without ever firing thrusters toward the cold side.",
        ],
        parent_lesson_id=lagrange["id"],
        parent_section_id=lagrange["sections"][2]["id"] if len(lagrange.get("sections", [])) > 2 else "",
        sections=[
            {
                "heading": "Five Layers of Vacuum Insulation",
                "body_md": (
                    "Rather than one thick blanket that would conduct heat across itself, JWST stacks five separated "
                    "aluminum- and silicon-coated Kapton sheets. Vacuum between layers blocks conduction and convection, "
                    "letting thermal radiation escape out the open edges."
                ),
            },
            {
                "heading": "Why Station-Keeping Never Pushes Back Toward Earth",
                "body_md": (
                    "Thrusters only sit on the warm, sun-facing spacecraft bus so hot exhaust never contaminates the cold mirrors. "
                    "Navigators deliberately aim slightly shy of the L2 crest so JWST never overshoots into a region requiring a sunward burn."
                ),
            },
        ],
        model_used="gemini-helium",
    )
    _write_sample_artifact(cfg.lesson_dir(uid, jwst["id"]))
    db.create_quiz(
        uid,
        jwst["id"],
        questions=[
            {
                "id": "q1",
                "type": "mc",
                "prompt": "Why does JWST use five separated thin Kapton membranes instead of one thick insulating shield?",
                "options": [
                    "Vacuum gaps block conduction so each layer radiates residual heat sideways into space.",
                    "Thick shields cannot be painted gold.",
                    "Five layers double solar panel efficiency.",
                    "The membranes trap liquid helium between them.",
                ],
                "correct_index": 0,
                "explanation": "Separating the layers with vacuum eliminates conductive heat transfer and drops temperature exponentially from layer 1 to layer 5.",
                "card_front": "Why does JWST separate its five sunshield layers with vacuum gaps?",
                "card_back": "Vacuum gaps prevent conductive heat transfer so each successive layer radiates heat sideways into space, reaching ~40 K passively.",
            },
            {
                "id": "q2",
                "type": "short",
                "prompt": "In one sentence, explain why JWST orbits around L2 in a wide halo instead of sitting directly at L2.",
                "options": [],
                "correct_index": -1,
                "explanation": "A wide halo orbit keeps JWST out of Earth's shadow so its solar panels receive constant power and prevents thermal shocks.",
                "card_front": "Why does JWST fly a halo orbit around L2 instead of parking on L2 itself?",
                "card_back": "To stay clear of Earth's shadow for uninterrupted solar power and stable cryogenic temperatures.",
            },
        ],
        model_used="gemini-helium",
    )

    # 3. Completed Root Lesson: Modern History — The Printing Press & Pamphlet Wars
    printing = db.create_lesson(
        uid,
        domain_key="history",
        domain_name="History",
        title="The Printing Press & Pamphlet Wars",
        subtitle="How cheap four-page broadsheets remade European politics a century before newspapers",
        hook=(
            "Before 1500, copying a treatise took a monastic scriptorium weeks. By 1520, a single workshop in "
            "Wittenberg could flood German markets with 4,000 vernacular pamphlets in a weekend."
        ),
        connections="Connects Gutenberg's alloy metallurgy to Reformation debates, vernacular literacy, and modern information ecosystems.",
        key_takeaways=[
            "Gutenberg's breakthrough was less the screw press than the hand mold casting uniform, reusable metal type.",
            "Short, cheap Flugschriften (flying writings) turned theological disputes into rapid mass-media debates.",
            "Censorship struggled because decentralized city-state printers could reprint banned texts across a border overnight.",
        ],
        threads=[
            {
                "title": "Coffeehouses & the 17th-Century Public Sphere",
                "domain_key": "history",
                "teaser": "How penny universities turned pamphlets and shipping lists into civic debate.",
            }
        ],
        sections=[
            {
                "heading": "The Real Invention: Precision Type Casting",
                "body_md": (
                    "Wine presses and block printing already existed. What unlocked scale was an adjustable **hand mold** "
                    "paired with a lead–tin–antimony alloy that cooled fast without shrinking, allowing printers to cast "
                    "thousands of identical letters quickly."
                ),
            },
            {
                "heading": "Pamphlets as Viral Media",
                "body_md": (
                    "Books remained costly, but 4- to 8-page quarto pamphlets with bold woodcut title pages cost roughly "
                    "the price of a loaf of bread. Readers read them aloud in taverns and markets, extending reach far beyond "
                    "literate elites."
                ),
            },
        ],
        model_used="gemini-helium",
    )
    print_quiz = db.create_quiz(
        uid,
        printing["id"],
        questions=[
            {
                "id": "q1",
                "type": "mc",
                "prompt": "Which component was Gutenberg's decisive technical breakthrough for scalable printing?",
                "options": [
                    "The adjustable hand mold and lead-tin-antimony type alloy",
                    "Inventing paper from wood pulp",
                    "Steam-powered rotary cylinders",
                    "Standardized postal stamps",
                ],
                "correct_index": 0,
                "explanation": "Uniform, durable, rapidly cast metal letters made movable type practical at commercial scale.",
                "card_front": "What was Gutenberg's decisive technical breakthrough beyond the screw press?",
                "card_back": "The adjustable hand mold and lead-tin-antimony alloy for rapidly casting uniform, reusable metal type.",
            }
        ],
        model_used="gemini-helium",
    )
    db.save_quiz_result(
        uid,
        print_quiz["id"],
        answers={"q1": {"type": "mc", "chosen_index": 0, "correct_index": 0, "correct": True}},
        score=1,
        total=1,
        complete=True,
    )
    db.mark_lesson_status(uid, printing["id"], "completed")
    db.save_recommendation_batch(
        uid,
        scope_type="lesson",
        scope_key=printing["id"],
        scope_label=printing["title"],
        books=[
            {
                "title": "The Printing Revolution in Early Modern Europe",
                "creator": "Elizabeth Eisenstein",
                "why": "Classic synthesis of how print standardized texts, maps, and scientific exchange.",
                "url": "https://openlibrary.org/search?q=The+Printing+Revolution+in+Early+Modern+Europe",
            }
        ],
        videos=[
            {
                "title": "How Gutenberg's Type Mold Actually Worked",
                "creator": "Early Print Workshop",
                "why": "Hands-on demonstration of punchcutting, matrices, and casting molten type metal.",
                "url": "https://www.youtube.com/results?search_query=gutenberg+hand+mold+type+casting",
            }
        ],
        model_used="gemini-helium",
    )

    # 4. Active In-Progress Lesson: Economics & Systems — Bretton Woods (most recently opened -> continue_lesson!)
    bretton = db.create_lesson(
        uid,
        domain_key="economics",
        domain_name="Economics & Systems",
        title="The Bretton Woods System & The 1971 Shock",
        subtitle="How 44 nations pegged global currencies to gold via the dollar — and why the Triffin dilemma broke it",
        hook=(
            "In July 1944, delegates at a New Hampshire resort hotel tried to solve a puzzle: how to keep exchange rates "
            "stable enough for trade without repeating the deflationary rigidity of the 1920s gold standard."
        ),
        connections="Connects monetary policy trilemmas, reserve currency dynamics, and modern floating exchange rates.",
        key_takeaways=[
            "Foreign currencies pegged to the US dollar, while the dollar alone remained convertible to gold at $35/oz.",
            "The Triffin dilemma meant supplying global dollar liquidity required persistent US deficits that undermined gold backing.",
            "In August 1971, closing the gold window ushered in today's fiat floating-rate architecture.",
        ],
        threads=[
            {
                "title": "The Impossible Trinity (Monetary Trilemma)",
                "domain_key": "economics",
                "teaser": "Why no country can simultaneously maintain fixed exchange rates, free capital flows, and independent monetary policy.",
            }
        ],
        sections=[
            {
                "heading": "Why Delegates Anchored the World to $35 Gold",
                "body_md": (
                    "Interwar competitive devaluations had shattered international trade. Bretton Woods paired "
                    "adjustable dollar pegs with capital controls and the newly created IMF to cushion temporary balance-of-payments shocks."
                ),
            },
            {
                "heading": "The Triffin Dilemma",
                "body_md": (
                    "Economist Robert Triffin warned in 1960 that the system carried an internal contradiction: "
                    "world trade needed ever more dollars in foreign reserves, yet as overseas dollar claims surpassed "
                    "US Fort Knox gold holdings, confidence in the $35/oz peg inevitably cracked."
                ),
            },
        ],
        model_used="gemini-helium",
    )

    # 5. FSRS Flashcards across states (due today, struggling/learning, new, mastered/forecast)
    card_defs: list[tuple[dict[str, Any], dict[str, Any] | None]] = [
        (
            {
                "lesson_id": lagrange["id"],
                "front": "Why does a spacecraft at Sun–Earth L2 match Earth's 1-year orbit even though it is farther from the Sun?",
                "back": "Earth's inward gravitational pull adds to the Sun's pull, supplying the extra centripetal force needed to orbit faster.",
                "hint": "Vector sum of Sun + Earth gravity",
            },
            {
                "state": "review",
                "stability": 6.5,
                "difficulty": 4.7,
                "reps": 4,
                "lapses": 0,
                "interval_days": 6.0,
                "due_dt": now_utc - timedelta(hours=5),
                "last_reviewed_dt": now_utc - timedelta(days=6),
            },
        ),
        (
            {
                "lesson_id": printing["id"],
                "front": "What was Gutenberg's decisive breakthrough beyond the wooden screw press?",
                "back": "The adjustable hand mold and lead–tin–antimony alloy that rapidly cast uniform, durable metal type.",
                "hint": "Metallurgy + interchangeable letters",
            },
            {
                "state": "review",
                "stability": 5.0,
                "difficulty": 5.1,
                "reps": 3,
                "lapses": 0,
                "interval_days": 5.0,
                "due_dt": now_utc - timedelta(hours=2),
                "last_reviewed_dt": now_utc - timedelta(days=5),
            },
        ),
        (
            {
                "lesson_id": bretton["id"],
                "front": "What is the Triffin dilemma in a reserve-currency gold-exchange system?",
                "back": "Supplying enough reserve currency for global trade requires deficits that eventually erode confidence in gold convertibility.",
                "hint": "Liquidity vs. credibility",
            },
            {
                "state": "relearning",
                "stability": 1.2,
                "difficulty": 7.9,
                "reps": 6,
                "lapses": 3,
                "interval_days": 0.5,
                "due_dt": now_utc - timedelta(hours=1),
                "last_reviewed_dt": now_utc - timedelta(hours=14),
            },
        ),
        (
            {
                "lesson_id": jwst["id"],
                "front": "Why does JWST fly a wide halo orbit around L2 instead of sitting directly at L2?",
                "back": "To stay outside Earth's eclipse shadow for continuous solar power and stable passive cooling.",
                "hint": "Think power & umbra",
            },
            None,  # new card (due now)
        ),
        (
            {
                "lesson_id": bretton["id"],
                "front": "At what fixed rate was the US dollar convertible to gold under Bretton Woods?",
                "back": "$35 per troy ounce of gold (for foreign central banks) until August 1971.",
                "hint": "1944 to 1971 peg",
            },
            None,  # new card (due now)
        ),
        (
            {
                "lesson_id": lagrange["id"],
                "front": "Which two Lagrange points are naturally stable, and what force stabilizes them?",
                "back": "L4 and L5 — stabilized by the Coriolis force in the rotating frame.",
                "hint": "Trojan asteroids sit here",
            },
            {
                "state": "review",
                "stability": 28.0,
                "difficulty": 3.0,
                "reps": 7,
                "lapses": 0,
                "interval_days": 26.0,
                "due_dt": now_utc + timedelta(days=3),
                "last_reviewed_dt": now_utc - timedelta(days=23),
            },
        ),
        (
            {
                "lesson_id": printing["id"],
                "front": "What were 'Flugschriften' during the 1520s European pamphlet wars?",
                "back": "Cheap 4–8 page vernacular quarto pamphlets with woodcuts that spread rapid political and religious debates.",
                "hint": "Literally 'flying writings'",
            },
            {
                "state": "review",
                "stability": 36.0,
                "difficulty": 2.8,
                "reps": 8,
                "lapses": 0,
                "interval_days": 34.0,
                "due_dt": now_utc + timedelta(days=11),
                "last_reviewed_dt": now_utc - timedelta(days=23),
            },
        ),
    ]
    created_cards: list[dict[str, Any]] = []
    for c_kwargs, fsrs in card_defs:
        card = db.create_card(uid, **c_kwargs)
        if fsrs is not None:
            _set_card_fsrs(db, uid, card["id"], **fsrs)
        created_cards.append(card)

    # Past review logs across the last 5 days (populates 30-day recall rate & review insights)
    for offset in range(5):
        dt = now_utc - timedelta(days=offset, hours=1)
        _insert_review_log(
            db,
            uid,
            created_cards[offset % len(created_cards)]["id"],
            grade=3 if offset != 2 else 1,
            elapsed_ms=4100,
            interval_days=5.0,
            reviewed_dt=dt,
        )
        _insert_review_log(
            db,
            uid,
            created_cards[(offset + 2) % len(created_cards)]["id"],
            grade=4,
            elapsed_ms=2900,
            interval_days=12.0,
            reviewed_dt=dt - timedelta(minutes=4),
        )

    # 6. Reading & Watch Shelf entries (books & videos in both saved & done states)
    shelf_1 = db.add_shelf_item(
        uid,
        kind="book",
        title="The Printing Revolution in Early Modern Europe",
        creator="Elizabeth Eisenstein",
        why="Sharp synthesis of how movable type reshaped scientific standardization and public debate.",
        url="https://openlibrary.org/search?q=The+Printing+Revolution+in+Early+Modern+Europe",
        lesson_id=printing["id"],
        note="Great chapter on mapmakers and astronomical tables.",
    )
    db.update_shelf_item(uid, shelf_1["id"], status="done")

    db.add_shelf_item(
        uid,
        kind="book",
        title="The Battle of Bretton Woods",
        creator="Benn Steil",
        why="Vivid narrative of John Maynard Keynes and Harry Dexter White negotiating the postwar monetary order.",
        url="https://openlibrary.org/search?q=The+Battle+of+Bretton+Woods+Benn+Steil",
        lesson_id=bretton["id"],
        note="Queued for weekend reading.",
    )
    db.add_shelf_item(
        uid,
        kind="video",
        title="Why Webb Orbits Nothing (Lagrange Points Explained)",
        creator="Veritasium / Orbital Mechanics",
        why="Clear visual intuition for rotating potential contours and L2 halo orbits.",
        url="https://www.youtube.com/results?search_query=lagrange+points+james+webb+orbit",
        lesson_id=lagrange["id"],
    )
    shelf_4 = db.add_shelf_item(
        uid,
        kind="video",
        title="Engineering the 5-Layer JWST Sunshield",
        creator="NASA Goddard",
        why="Walkthrough of tensioning membranes and passive 40 K thermal design.",
        url="https://www.youtube.com/results?search_query=nasa+jwst+sunshield+engineering",
        lesson_id=jwst["id"],
    )
    db.update_shelf_item(uid, shelf_4["id"], status="done")

    # 7. Pre-seeded AI Guide thread with a live pending proposal card (ready for Apply + Undo!)
    thread = db.create_advisor_thread(
        uid,
        lesson_id=jwst["id"],
        title="L2 Halo Orbits & Sunshield",
        model="gemini-4-neon-medium",
    )
    db.add_advisor_message(
        uid,
        thread["id"],
        role="user",
        content="Can you turn the JWST sunshield physics into a crisp flashcard for my deck?",
    )
    prop_card = normalize_proposal(
        {
            "action": "add_card",
            "title": "Save flashcard: JWST 5-layer Kapton cooling",
            "summary": "Add a flashcard explaining why vacuum gaps beat a single thick shield.",
            "payload": {
                "lesson_id": jwst["id"],
                "front": "Why does JWST use five separated Kapton layers instead of one thick insulating sheet?",
                "back": "Vacuum gaps stop thermal conduction so each layer radiates residual heat sideways into space, dropping temperatures from 85 °C to -233 °C passively.",
                "hint": "Vacuum blocks conduction; open edges radiate heat",
            },
        }
    )
    db.add_advisor_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "The key physical trick is **radiative staging across vacuum gaps**: conduction vanishes between "
            "separated membranes, so each layer emits heat sideways into space and hands a fraction of the flux "
            "to the next layer.\n\n"
            "I drafted a concise card linked to your JWST lesson below — apply it to add it straight to your Review deck."
        ),
        proposals=[prop_card],
        model="gemini-4-neon-medium",
    )

    return {
        "lessons": 4,
        "quizzes": 3,
        "cards": len(created_cards),
        "shelf_items": 4,
        "artifacts": 1,
        "proposals": 1,
    }


def _seed_near_cap_usage(db: Database, cfg: Settings, uid: str) -> None:
    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    in_tok = int(target_tokens * 0.75)
    out_tok = max(1, target_tokens - in_tok)
    db.record_usage(
        uid,
        workflow="sample_guide_turn",
        model="gemini-4-neon-medium",
        auth_mode="api_key",
        input_tokens=in_tok,
        output_tokens=out_tok,
        total_tokens=target_tokens,
        cost_usd=target_usd,
    )


def seed_learn_sample(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Learn scenario into the sample user's isolated workspace."""
    _ = request
    uid = str(user["id"])
    now_utc = datetime.now(UTC)

    if scenario == "empty":
        return {"lessons": 0, "cards": 0}
    counts = _seed_rich_learn(db, cfg, uid, now_utc)
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, uid)
        counts["usage_events"] = 1
    return counts


def build_learn_sample_provider(db: Database, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=LEARN_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_learn_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_learn_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_learn_sample_data(db, user),
    )


__all__ = [
    "LEARN_SAMPLE_SCENARIOS",
    "build_learn_sample_provider",
    "has_learn_sample_data",
    "reset_learn_sample",
    "seed_learn_sample",
]
