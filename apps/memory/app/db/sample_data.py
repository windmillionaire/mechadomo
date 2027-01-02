"""Virtual +sample workspace seeding for Memory."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from toolbox_core.fsrs import to_iso_utc
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider

from app.config import Settings

if TYPE_CHECKING:
    from app.db import MemoryDB

_PORTRAIT_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120" fill="none">'
    '<rect width="120" height="120" rx="16" fill="#e4f4ee"/>'
    '<circle cx="60" cy="44" r="20" fill="#146350"/>'
    '<path d="M26 104c4-20 18-30 34-30s30 10 34 30" fill="#146350"/>'
    '<circle cx="60" cy="44" r="14" fill="#66d4b8" fill-opacity="0.3"/>'
    "</svg>"
)

_ORBIT_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 220 100" fill="none">'
    '<rect width="220" height="100" rx="10" fill="#131518"/>'
    '<circle cx="48" cy="50" r="16" fill="#f0b35c"/>'
    '<circle cx="136" cy="50" r="9" fill="#6cb2eb"/>'
    '<circle cx="176" cy="50" r="4" fill="#66d4b8"/>'
    '<line x1="64" y1="50" x2="172" y2="50" stroke="#9aa3b2" stroke-dasharray="4 3"/>'
    '<text x="170" y="34" fill="#66d4b8" font-size="11" font-family="sans-serif">L2</text>'
    "</svg>"
)

MEMORY_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Multi-deck review, TTS & people",
        description="Spanish (MX) with TTS & daily cap, Astrophysics, Linear Algebra, and People & Names",
    ),
)


def _extract_email(sample_user: Mapping[str, Any] | str) -> str:
    if isinstance(sample_user, Mapping):
        return str(sample_user.get("email") or "").strip().lower()
    return str(sample_user or "").strip().lower()


def seed_memory_sample(db: MemoryDB, user_email: str) -> dict[str, Any]:
    user = db.upsert_user(email=user_email, name="Sample Learner", role="member")
    uid = user["id"]
    db.clear_user_data(uid)

    now = datetime.now(UTC)
    past = to_iso_utc(now - timedelta(hours=3))
    future_2d = to_iso_utc(now + timedelta(days=2))

    # 1. Spanish (MX) with TTS & daily_new_limit=12
    db.ensure_deck(uid, "Spanish (MX)", daily_new_limit=12, tts_dialect="es-MX")
    c_es_listen = db.create_card(
        uid,
        deck="Spanish (MX)",
        card_type="basic",
        front="Listen to the café phrase: «¿Me puede traer la cuenta, por favor?»",
        back="Could you bring me the check, please?",
        hint="Polite restaurant request",
        notes="Common everyday phrasing in Mexico City.",
        tags=["café", "travel"],
        tts_dialect="es-MX",
        audio_first=True,
        audio_text="¿Me puede traer la cuenta, por favor?",
        source_app="language",
        source_label="Spanish (MX) · Café",
        fsrs_state={
            "state": "review",
            "stability": 4.2,
            "difficulty": 4.8,
            "reps": 3,
            "lapses": 0,
            "interval_days": 4.0,
            "due_at": past,
            "last_reviewed_at": to_iso_utc(now - timedelta(days=4)),
        },
    )
    db.create_card(
        uid,
        deck="Spanish (MX)",
        card_type="cloze",
        front="Ayer yo {{c1::tuve}} que salir temprano. (tener, preterite)",
        back="Irregular preterite stem: tuv-.",
        tags=["verbs", "preterite"],
        tts_dialect="es-MX",
        source_app="language",
        source_label="Spanish (MX) · Verbs",
    )

    # 2. Astrophysics (from Learn with SVG diagram)
    db.ensure_deck(uid, "Astrophysics")
    db.create_card(
        uid,
        deck="Astrophysics",
        card_type="basic",
        front="Why does JWST orbit the Sun–Earth L2 point instead of sitting in Earth's shadow?",
        back="A halo orbit around L2 keeps Sun, Earth, and Moon on one side of its sunshield while keeping solar panels lit.",
        hint="Think thermal shield + solar power",
        svg_markup=_ORBIT_SVG,
        tags=["space", "orbits"],
        source_app="learn",
        source_label="Lagrange Points",
        fsrs_state={
            "state": "review",
            "stability": 6.5,
            "difficulty": 5.1,
            "reps": 4,
            "lapses": 0,
            "interval_days": 6.0,
            "due_at": past,
            "last_reviewed_at": to_iso_utc(now - timedelta(days=6)),
        },
    )

    # 3. Linear Algebra (from Study Error Log — marked as leech to demonstrate Needs Care)
    db.ensure_deck(uid, "Linear Algebra")
    db.create_card(
        uid,
        deck="Linear Algebra",
        card_type="cloze",
        front="A square matrix $A$ is invertible if and only if {{c1::$\\det(A) \\neq 0$}}.",
        back="Equivalent to full rank and trivial null space.",
        hint="Next-time rule from Practice Test #2",
        tags=["error-log", "determinants"],
        source_app="study",
        source_label="Linear Algebra · Error Log",
        fsrs_state={
            "state": "relearning",
            "stability": 1.4,
            "difficulty": 7.6,
            "reps": 5,
            "lapses": 3,
            "interval_days": 1.0,
            "due_at": past,
            "last_reviewed_at": to_iso_utc(now - timedelta(days=1)),
        },
    )

    # 4. People & Names (with portrait SVG)
    db.ensure_deck(uid, "People & Names")
    db.create_card(
        uid,
        deck="People & Names",
        card_type="basic",
        front="Next-door neighbor on Cedar St (golden retriever named Biscuit)",
        back="Maya Lin-Patel — architect, moved from Seattle in autumn",
        hint="Met at block potluck",
        svg_markup=_PORTRAIT_SVG,
        tags=["neighbors"],
        fsrs_state={
            "state": "review",
            "stability": 12.0,
            "difficulty": 4.2,
            "reps": 5,
            "lapses": 0,
            "interval_days": 12.0,
            "due_at": future_2d,
            "last_reviewed_at": to_iso_utc(now - timedelta(days=10)),
        },
    )

    # Record a synthetic review log yesterday so 30d recall & streak render cleanly
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO review_logs (
                id, client_review_id, card_id, deck_id, user_id, grade, elapsed_ms,
                interval_days, was_new, prev_state_json, reviewed_at, created_at
            ) VALUES (?, '', ?, ?, ?, 3, 2400, 4.0, 0, '{}', ?, ?)""",
            (
                "rev_sample_1",
                c_es_listen["id"],
                c_es_listen["deck_id"],
                uid,
                to_iso_utc(now - timedelta(days=1)),
                to_iso_utc(now - timedelta(days=1)),
            ),
        )
    return {"seeded": True, "user_id": uid}


def build_memory_sample_provider(db: MemoryDB, _cfg: Settings) -> SampleWorkspaceProvider:
    def _seed(
        sample_user: Mapping[str, Any] | str,
        scenario: str = "rich",
        _request: Any = None,
    ) -> dict[str, Any]:
        email = _extract_email(sample_user)
        if str(scenario or "").strip().lower() == "empty":
            user = db.upsert_user(email=email, name="Sample Learner", role="member")
            db.clear_user_data(user["id"])
            return {"seeded": True, "cards": 0, "user_id": user["id"]}
        return seed_memory_sample(db, email)

    def _reset(sample_user: Mapping[str, Any] | str, _request: Any = None) -> dict[str, Any]:
        email = _extract_email(sample_user)
        user = db.get_user_by_email(email)
        if user:
            db.clear_user_data(user["id"])
        return {"reset": True}

    def _has_data(sample_user: Mapping[str, Any] | str, _request: Any = None) -> bool:
        email = _extract_email(sample_user)
        user = db.get_user_by_email(email)
        if not user:
            return False
        return bool(db.list_decks(user["id"]))

    return SampleWorkspaceProvider(
        scenarios=MEMORY_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=_seed,
        reset=_reset,
        has_data=_has_data,
    )
