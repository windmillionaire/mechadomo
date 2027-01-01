"""Curated scenario seeders and clean reset for Language Lab Sample Workspace."""

from __future__ import annotations

import shutil
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import Request

from app.config import Settings
from app.db import Database
from app.db.schema import _new_id
from app.fsrs import to_iso_utc
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz, resolve_settings_suite_prefs_db
from toolbox_core.proposals import normalize_proposal
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider
from toolbox_core.tz import resolve_request_tz, today_in_tz

LANGUAGE_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Spanish B1 & Japanese N5",
        description=(
            "Two active language profiles with FSRS cards across states, review streak, "
            "speaking drills & feedback, saved videos, and a pending AI Tutor proposal"
        ),
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Student near budget cap",
        description="Spanish B1 & Japanese N5 plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Clean blank workspace for reviewing onboarding and empty deck states",
        default_role="member",
    ),
)


def reset_language_sample(db: Database, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all language profiles, cards, reviews, speaking data, videos, threads, usage, and files."""
    uid = str(user["id"])
    removed: dict[str, int] = {}
    with db.transaction() as conn:
        for table in ("language_profiles", "advisor_threads", "usage_logs"):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
        conn.execute(
            "UPDATE users SET active_profile_id = '', accent_mode = 'deep' WHERE id = ?",
            (uid,),
        )
    ws_parent = cfg.users_dir / uid
    if ws_parent.is_dir():
        shutil.rmtree(ws_parent, ignore_errors=True)
    return removed


def has_language_sample_data(db: Database, user: dict[str, Any]) -> bool:
    uid = str(user["id"])
    with db.connect() as conn:
        for table in ("cards", "videos", "speaking_attempts", "advisor_threads"):
            row = conn.execute(
                f"SELECT 1 FROM {table} WHERE user_id = ? LIMIT 1",
                (uid,),
            ).fetchone()
            if row is not None:
                return True
    return False


def _set_card_fsrs_state(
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
    last_iso = to_iso_utc(last_reviewed_dt) if last_reviewed_dt is not None else ""
    with db.connect() as conn:
        conn.execute(
            """UPDATE card_reviews
               SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                   interval_days = ?, due_at = ?, last_reviewed_at = ?
               WHERE card_id = ? AND user_id = ?""",
            (
                state,
                stability,
                difficulty,
                reps,
                lapses,
                interval_days,
                to_iso_utc(due_dt),
                last_iso,
                card_id,
                uid,
            ),
        )


def _insert_review_log(
    db: Database,
    uid: str,
    profile_id: str,
    card_id: str,
    *,
    grade: int,
    elapsed_ms: int,
    reviewed_dt: datetime,
) -> None:
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO review_logs (
                id, user_id, profile_id, card_id, grade, elapsed_ms,
                speaking_attempt_id, client_review_id, prev_state_json, reviewed_at
            ) VALUES (?, ?, ?, ?, ?, ?, '', '', '{}', ?)""",
            (
                _new_id("rev"),
                uid,
                profile_id,
                card_id,
                int(grade),
                int(elapsed_ms),
                to_iso_utc(reviewed_dt),
            ),
        )


def _seed_spanish_profile(db: Database, uid: str, today: date, now_utc: datetime) -> tuple[str, dict[str, int]]:
    prof = db.create_blank_profile(
        uid,
        name="Spanish — B1 Barcelona",
        target_lang="es",
        spoken_dialect="es-MX",
        listening_dialect="es-ES",
        secondary_lang="ca",
        cefr_level="B1",
        goal_title="Barcelona Trip",
        goal_date=(today + timedelta(days=42)).isoformat(),
        interests=[
            "tapas & cafés",
            "neighborhood walks",
            "podcasts & street interviews",
            "travel transit",
        ],
        notes=(
            "Keep natural Latin American Spanish pronunciation (seseo & ustedes). "
            "Focus on crisp single-tap R, Spain listening comprehension, and survival Catalan signs."
        ),
        daily_new_limit=12,
        activate=True,
    )
    pid = prof["id"]
    db.update_profile(
        uid,
        pid,
        {
            "placement": {
                "cefr_level": "B1",
                "summary": "Comfortable everyday Spanish; ready for rapid Spain listening and natural café phrasing.",
                "strengths": ["Clear vowels", "Confident present & past tense"],
                "focus_areas": ["Single-tap R clarity", "Vosotros recognition"],
                "recommended_daily_new": 12,
                "evaluated_at": to_iso_utc(now_utc - timedelta(days=9)),
            }
        },
    )

    # Saved listening / YouTube videos (1 watched + analyzed, 1 queued)
    v_watched = db.upsert_video(
        uid,
        pid,
        youtube_id="bcnTapasDemo1",
        title="Cómo pedir tapas y café en Gràcia (Barcelona)",
        channel="Español en la Calle",
        duration_sec=385,
        topic_tag="Food & Tapas",
        dialect_tag="Spain (Barcelona)",
        cefr_estimate="B1",
        status="watched",
    )
    db.save_video_breakdown(
        uid,
        v_watched["id"],
        {
            "summary": "Walkthrough of ordering coffee, vermut, and shared plates at neighborhood bars in Gràcia.",
            "speech_pace": "moderate-fast",
            "dialect_tag": "Spain (Barcelona)",
            "cefr_estimate": "B1",
            "dialect_notes": [
                "Locals frequently use '¿Me pones...?' instead of '¿Me das...?' when ordering.",
                "Shopkeepers often open with Catalan 'Bon dia' before switching effortlessly to Spanish.",
            ],
            "key_phrases": [
                {
                    "id": "kp_1",
                    "start_sec": 42,
                    "end_sec": 48,
                    "timestamp": "0:42",
                    "phrase": "¿Me pones un café con hielo para llevar, por favor?",
                    "meaning": "Could I get an iced coffee to go, please?",
                    "note": "Classic Spain café order using 'poner'.",
                    "card_type": "speak",
                },
                {
                    "id": "kp_2",
                    "start_sec": 128,
                    "end_sec": 135,
                    "timestamp": "2:08",
                    "phrase": "¿Qué nos recomiendas para picar?",
                    "meaning": "What do you recommend for sharing/nibbling?",
                    "note": "'Picar' means snacking or sharing tapas.",
                    "card_type": "recall",
                },
            ],
            "comprehension_checks": [
                {
                    "question": "Why does the host ask for a glass with ice separately?",
                    "answer": "In Spain, café con hielo arrives as hot espresso beside a glass of ice.",
                }
            ],
            "model_used": "gemini-4-neon",
        },
        dialect_tag="Spain (Barcelona)",
        cefr_estimate="B1",
    )
    with db.connect() as conn:
        conn.execute(
            "UPDATE videos SET analyzed_at = ? WHERE id = ?",
            (to_iso_utc(now_utc - timedelta(days=2)), v_watched["id"]),
        )

    db.upsert_video(
        uid,
        pid,
        youtube_id="bcnMetroDemo2",
        title="Un paseo por El Born y consejos del metro",
        channel="Barcelona Cotidiana",
        duration_sec=440,
        topic_tag="Transit & Neighborhoods",
        dialect_tag="Spain (Barcelona)",
        cefr_estimate="B1",
        status="queued",
    )

    # FSRS Flashcards across states: due today, struggling leech, new, tomorrow/forecast, mastered
    card_specs: list[tuple[dict[str, Any], dict[str, Any] | None]] = [
        # Due today (review)
        (
            {
                "deck": "Ordering & Cafés",
                "card_type": "speak",
                "front": "Order an iced coffee to go politely (Spain phrasing)",
                "back": "¿Me pones un café con hielo para llevar, por favor?",
                "example": "Bon dia, ¿me pones un café con hielo para llevar?",
                "notes": "Watch the single-tap r in 'para'.",
                "voice_dialect": "es-MX",
                "video_id": v_watched["youtube_id"],
                "clip_start_sec": 42,
                "clip_end_sec": 48,
            },
            {
                "state": "review",
                "stability": 6.4,
                "difficulty": 4.8,
                "reps": 4,
                "lapses": 0,
                "interval_days": 6.0,
                "due_dt": now_utc - timedelta(hours=4),
                "last_reviewed_dt": now_utc - timedelta(days=6),
            },
        ),
        (
            {
                "deck": "Ordering & Cafés",
                "card_type": "cloze",
                "front": "Complete: ¿Qué nos recomiendas ___ picar? (for sharing tapas)",
                "back": "para — used before infinitives for purpose",
                "example": "Pedimos unas bravas y croquetas para picar.",
                "notes": "Natural phrasing when asking a waiter for tapas ideas.",
                "voice_dialect": "es-MX",
            },
            {
                "state": "review",
                "stability": 4.2,
                "difficulty": 5.3,
                "reps": 3,
                "lapses": 0,
                "interval_days": 4.0,
                "due_dt": now_utc - timedelta(hours=2),
                "last_reviewed_dt": now_utc - timedelta(days=4),
            },
        ),
        (
            {
                "deck": "Listening & Idioms",
                "card_type": "listen",
                "front": "A cashier in Barcelona says: «¿Queréis bolsa o así está bien?» — What did they ask?",
                "back": "Do you all want a bag, or is it fine like this?",
                "example": "No hace falta bolsa, gracias, lo llevo en la mochila.",
                "notes": "Recognize Spain vosotros form 'queréis' (you all want).",
                "voice_dialect": "es-ES",
            },
            {
                "state": "review",
                "stability": 5.1,
                "difficulty": 5.8,
                "reps": 3,
                "lapses": 1,
                "interval_days": 5.0,
                "due_dt": now_utc - timedelta(minutes=45),
                "last_reviewed_dt": now_utc - timedelta(days=5),
            },
        ),
        # Struggling / leech card (lapses >= 3)
        (
            {
                "deck": "Daily Conversation",
                "card_type": "recall",
                "front": "Distinguish 'quedar con alguien' vs 'quedarse en un sitio'",
                "back": "'Quedar con' = meet up with someone; 'quedarse en' = stay at a place.",
                "example": "Quedamos con Laura a las ocho, y nos quedamos en Gràcia.",
                "notes": "Frequent leech — anchor with 'quedamos a las 8' (meet up).",
                "voice_dialect": "es-MX",
            },
            {
                "state": "relearning",
                "stability": 1.1,
                "difficulty": 8.4,
                "reps": 7,
                "lapses": 4,
                "interval_days": 0.5,
                "due_dt": now_utc - timedelta(hours=1),
                "last_reviewed_dt": now_utc - timedelta(hours=13),
            },
        ),
        # New cards (unreviewed)
        (
            {
                "deck": "Daily Conversation",
                "card_type": "recall",
                "front": "Ask politely if you can leave luggage before hotel check-in",
                "back": "Llegamos un poco temprano — ¿podríamos dejar las maletas hasta el check-in?",
                "example": "Sí claro, déjenlas aquí detrás de recepción.",
                "notes": "Polite conditional 'podríamos'.",
                "voice_dialect": "es-MX",
            },
            None,
        ),
        (
            {
                "deck": "Listening & Idioms",
                "card_type": "sign",
                "front": "Catalan transit sign: «Sortida · T-Casual 10 viatges»",
                "back": "Exit · 10-ride metro/bus pass",
                "example": "Sigue las señales de Sortida hacia la calle.",
                "notes": "Survival Catalan seen in every Barcelona metro station.",
                "voice_dialect": "es-ES",
            },
            None,
        ),
        # Forecast cards (due +1d, +2d)
        (
            {
                "deck": "Ordering & Cafés",
                "card_type": "recall",
                "front": "Ask for the bill and say you'll pay by card",
                "back": "¿Nos traes la cuenta, por favor? Pagamos con tarjeta.",
                "example": "Cuando puedas, la cuenta — con tarjeta, por favor.",
                "voice_dialect": "es-MX",
            },
            {
                "state": "review",
                "stability": 9.5,
                "difficulty": 4.1,
                "reps": 5,
                "lapses": 0,
                "interval_days": 9.0,
                "due_dt": now_utc + timedelta(days=1),
                "last_reviewed_dt": now_utc - timedelta(days=8),
            },
        ),
        (
            {
                "deck": "Daily Conversation",
                "card_type": "speak",
                "front": "Ask someone to repeat a bit more slowly",
                "back": "Disculpa, ¿me lo podrías repetir un poco más despacio?",
                "example": "Es que estoy practicando español y hablas un poco rápido.",
                "voice_dialect": "es-MX",
            },
            {
                "state": "review",
                "stability": 11.2,
                "difficulty": 4.4,
                "reps": 5,
                "lapses": 0,
                "interval_days": 11.0,
                "due_dt": now_utc + timedelta(days=2),
                "last_reviewed_dt": now_utc - timedelta(days=9),
            },
        ),
        # Mastered cards (long stability & interval)
        (
            {
                "deck": "Ordering & Cafés",
                "card_type": "recall",
                "front": "Say 'table for two on the patio, please'",
                "back": "Una mesa para dos en la terraza, por favor.",
                "example": "¿Tienen sitio en la terraza para dos?",
                "voice_dialect": "es-MX",
            },
            {
                "state": "review",
                "stability": 32.0,
                "difficulty": 2.9,
                "reps": 8,
                "lapses": 0,
                "interval_days": 30.0,
                "due_dt": now_utc + timedelta(days=12),
                "last_reviewed_dt": now_utc - timedelta(days=18),
            },
        ),
        (
            {
                "deck": "Listening & Idioms",
                "card_type": "listen",
                "front": "A local replies: «¡Vale, perfecto, ahora mismo te lo traigo!» — What does 'vale' mean here?",
                "back": "Okay / sounds good — everyday Spain equivalent of 'está bien'.",
                "example": "Vale, quedamos en la plaza a las siete.",
                "voice_dialect": "es-ES",
            },
            {
                "state": "review",
                "stability": 44.5,
                "difficulty": 2.6,
                "reps": 9,
                "lapses": 0,
                "interval_days": 42.0,
                "due_dt": now_utc + timedelta(days=24),
                "last_reviewed_dt": now_utc - timedelta(days=18),
            },
        ),
    ]

    created_cards: list[dict[str, Any]] = []
    for c_spec, fsrs_state in card_specs:
        card = db.add_card(uid, pid, source="sample", **c_spec)
        if fsrs_state is not None:
            _set_card_fsrs_state(db, uid, card["id"], **fsrs_state)
        created_cards.append(card)

    # 6-day consecutive review streak (including 2 reviews today)
    for day_offset in range(6):
        rev_day = today - timedelta(days=day_offset)
        rev_dt = datetime.combine(rev_day, time(15, 30), tzinfo=UTC)
        if rev_dt > now_utc:
            rev_dt = now_utc - timedelta(minutes=20 + day_offset * 10)
        c1 = created_cards[day_offset % len(created_cards)]
        c2 = created_cards[(day_offset + 3) % len(created_cards)]
        _insert_review_log(db, uid, pid, c1["id"], grade=3, elapsed_ms=3200, reviewed_dt=rev_dt)
        _insert_review_log(
            db,
            uid,
            pid,
            c2["id"],
            grade=4 if day_offset % 2 == 0 else 2,
            elapsed_ms=2800,
            reviewed_dt=rev_dt - timedelta(minutes=3),
        )

    # Speaking drills & recorded attempts (populates trouble_spots automatically)
    drill_cafe = db.add_speak_drill(
        uid,
        pid,
        title="Morning Bakery Order in Gràcia",
        category="scenario",
        difficulty="B1",
        prompt="Greet the barista warmly, order an iced coffee and a pastry to go, and ask if they take card.",
        target_phrase="Bon dia, ¿me pones un café con hielo y un cruasán para llevar? ¿Puedo pagar con tarjeta?",
        focus_sounds=["single_tap_r", "crisp_vowels"],
        source="sample",
    )
    drill_pairs = db.add_speak_drill(
        uid,
        pid,
        title="Single-Tap R vs Rolled RR",
        category="minimal_pairs",
        difficulty="B1",
        prompt="Contrast 'pero' (but) vs 'perro' (dog) and 'caro' (expensive) vs 'carro' (cart) at steady conversational speed.",
        target_phrase="Pero el perro caro corre rápido por el parque.",
        focus_sounds=["single_tap_r", "rolled_rr"],
        source="sample",
    )
    db.add_speak_drill(
        uid,
        pid,
        title="Shadowing: Ordering Tapas for Two",
        category="shadowing",
        difficulty="B1",
        prompt="Match natural phrase grouping while asking for two house recommendations and checking ingredients.",
        target_phrase="Buenas, ¿qué nos recomiendas para picar entre dos? Que no lleve marisco, por favor.",
        focus_sounds=["phrase_rhythm", "linking_vowels"],
        source="sample",
    )

    db.record_speaking_attempt(
        uid,
        pid,
        drill_id=drill_cafe["id"],
        prompt_text=drill_cafe["prompt"],
        target_text=drill_cafe["target_phrase"],
        duration_sec=5.8,
        blind_heard="Bon dia, me pones un café con hielo pala llevar y puedo pagar con tarjeta",
        intelligibility="understood_with_accent",
        headline="Easily understood right away — crisp up the single-tap R in 'para llevar'.",
        fixes=[
            {
                "sound": "Single-tap r in 'para'",
                "what_happened": "Tongue lingered slightly, sounding close to 'pala'.",
                "how_to_fix": "Tap the tongue tip once lightly against the ridge behind your upper teeth.",
            }
        ],
        natural_alt="Bon dia, ¿me pones un café con hielo para llevar? ¿Aceptan tarjeta?",
        trouble_tags=[
            {
                "tag": "single_tap_r",
                "label": "Single-tap R clarity",
                "category": "accent",
                "tip": "Keep the tap brief and light — like the 'tt' in American English 'butter'.",
            }
        ],
        ambiguous_spans=["pala llevar"],
        first_listen_clarity="minor_effort",
        model_used="gemini-4-neon",
        eval_mode="deep",
    )
    db.record_speaking_attempt(
        uid,
        pid,
        drill_id=drill_pairs["id"],
        prompt_text=drill_pairs["prompt"],
        target_text=drill_pairs["target_phrase"],
        duration_sec=4.4,
        blind_heard="Pero el perro caro corre rápido por el parque",
        intelligibility="clear_natural",
        headline="Clean contrast between tap-R and rolled-RR across the full sentence.",
        fixes=[],
        natural_alt="Pero el perro caro corre rápido por el parque.",
        trouble_tags=[
            {
                "tag": "vosotros_listening",
                "label": "Spain vosotros endings",
                "category": "listening",
                "tip": "Listen for -áis/-éis/-ís endings in plural casual questions like '¿queréis?'.",
            }
        ],
        ambiguous_spans=[],
        first_listen_clarity="immediate",
        model_used="gemini-4-neon",
        eval_mode="deep",
    )

    # Pre-seeded AI Tutor thread with a live pending proposal card
    thread = db.create_thread(uid, pid, "Tap-R & Café Phrasing")
    db.add_message(
        uid,
        thread["id"],
        role="user",
        content="I keep slipping on 'para' vs 'pala' when ordering quickly. Can you draft 2 focused café cards?",
    )
    pending_prop = normalize_proposal(
        {
            "action": "add_cards",
            "title": "Add 2 Tap-R Café Cards",
            "summary": "Two short speak cards practicing crisp single-tap R in everyday bakery orders.",
            "payload": {
                "cards": [
                    {
                        "deck": "Ordering & Cafés",
                        "card_type": "speak",
                        "front": "Ask for two pastries to go",
                        "back": "¿Me pones dos ensaimadas para llevar?",
                        "example": "Para llevar, por favor — gracias.",
                        "notes": "Focus on a light, quick tongue tap on 'para'.",
                        "voice_dialect": "es-MX",
                    },
                    {
                        "deck": "Ordering & Cafés",
                        "card_type": "speak",
                        "front": "Ask if the kitchen is still open for dinner",
                        "back": "Disculpa, ¿todavía tienen la cocina abierta para cenar?",
                        "example": "Sí, cerramos cocina a las diez y media.",
                        "notes": "Link 'abierta para' smoothly without pausing.",
                        "voice_dialect": "es-MX",
                    },
                ]
            },
        }
    )
    pending_prop["kind"] = "add_cards"
    db.add_message(
        uid,
        thread["id"],
        role="assistant",
        content=(
            "Your latest speaking attempt came through clearly — the only recurring friction is the "
            "single-tap **r** inside *para llevar*. Saying it like the quick flap in English *butter* "
            "keeps it crisp without slipping into *l*.\n\n"
            "I drafted two targeted café speak cards below so you can drill that sound in realistic phrases."
        ),
        proposals=[pending_prop],
        model="gemini-4-neon-medium",
        duration_seconds=1.1,
    )

    return pid, {
        "cards": len(created_cards),
        "drills": 3,
        "speaking_attempts": 2,
        "videos": 2,
        "proposals": 1,
    }


def _seed_japanese_profile(db: Database, uid: str, today: date, now_utc: datetime) -> dict[str, int]:
    prof = db.create_blank_profile(
        uid,
        name="Japanese — N5 Foundations",
        target_lang="ja",
        spoken_dialect="ja-JP",
        listening_dialect="ja-JP",
        secondary_lang="",
        cefr_level="A1",
        goal_title="Autumn Tokyo Trip",
        goal_date=(today + timedelta(days=110)).isoformat(),
        interests=["ramen & cafés", "trains & stations", "daily etiquette"],
        notes="Focus on crisp vowel length, natural -masu/-desu endings, and polite station/shop phrasing.",
        daily_new_limit=8,
        activate=False,
    )
    pid = prof["id"]

    ja_specs: list[tuple[dict[str, Any], dict[str, Any] | None]] = [
        (
            {
                "deck": "Dining & Shops",
                "card_type": "speak",
                "front": "Politely say 'Excuse me, one iced coffee please'",
                "back": "すみません、アイスコーヒーを一つお願いします。(Sumimasen, aisu kōhī o hitotsu onegaishimasu.)",
                "example": "店内で飲みます。(Tennai de nomimasu — I'll drink it here.)",
                "notes": "Keep long vowel in コーヒー (kōhī).",
                "voice_dialect": "ja-JP",
            },
            {
                "state": "review",
                "stability": 4.5,
                "difficulty": 5.0,
                "reps": 3,
                "lapses": 0,
                "interval_days": 4.0,
                "due_dt": now_utc - timedelta(hours=3),
                "last_reviewed_dt": now_utc - timedelta(days=4),
            },
        ),
        (
            {
                "deck": "Transit & Stations",
                "card_type": "listen",
                "front": "A shop clerk asks: «袋はご利用ですか？» (Fukuro wa go-riyō desu ka?) — What did they ask?",
                "back": "Would you like a bag?",
                "example": "大丈夫です、ありがとうございます。(Daijōbu desu — I'm fine without one.)",
                "voice_dialect": "ja-JP",
            },
            {
                "state": "review",
                "stability": 3.8,
                "difficulty": 5.5,
                "reps": 2,
                "lapses": 0,
                "interval_days": 3.0,
                "due_dt": now_utc - timedelta(hours=1),
                "last_reviewed_dt": now_utc - timedelta(days=3),
            },
        ),
        (
            {
                "deck": "Transit & Stations",
                "card_type": "recall",
                "front": "Ask 'Which platform is the Yamanote Line?'",
                "back": "山手線は何番線ですか？ (Yamanote-sen wa nan-bansen desu ka?)",
                "example": "三番線ですよ。(San-bansen desu yo — Platform 3.)",
                "voice_dialect": "ja-JP",
            },
            None,
        ),
        (
            {
                "deck": "Dining & Shops",
                "card_type": "recall",
                "front": "Ask for the check politely at a restaurant",
                "back": "お会計をお願いします。(Okaikei o onegaishimasu.)",
                "example": "カードで払えますか？ (Can I pay by card?)",
                "voice_dialect": "ja-JP",
            },
            None,
        ),
        (
            {
                "deck": "Dining & Shops",
                "card_type": "recall",
                "front": "Say 'Thank you for the meal' when leaving a restaurant",
                "back": "ごちそうさまでした！(Gochisōsama deshita!)",
                "example": "とても美味しかったです。ごちそうさまでした！",
                "voice_dialect": "ja-JP",
            },
            {
                "state": "review",
                "stability": 24.0,
                "difficulty": 3.1,
                "reps": 6,
                "lapses": 0,
                "interval_days": 22.0,
                "due_dt": now_utc + timedelta(days=5),
                "last_reviewed_dt": now_utc - timedelta(days=17),
            },
        ),
    ]
    created: list[dict[str, Any]] = []
    for spec, fsrs in ja_specs:
        card = db.add_card(uid, pid, source="sample", **spec)
        if fsrs is not None:
            _set_card_fsrs_state(db, uid, card["id"], **fsrs)
        created.append(card)

    for offset in (0, 1, 2):
        dt = now_utc - timedelta(days=offset, hours=2)
        _insert_review_log(db, uid, pid, created[offset % len(created)]["id"], grade=3, elapsed_ms=3400, reviewed_dt=dt)

    db.add_speak_drill(
        uid,
        pid,
        title="Konbini Checkout Routine",
        category="scenario",
        difficulty="A1",
        prompt="Decline a plastic bag politely and ask to pay with IC card.",
        target_phrase="袋は大丈夫です。Suicaでお願いします。",
        focus_sounds=["vowel_length", "polite_cadence"],
        source="sample",
    )
    db.add_speak_drill(
        uid,
        pid,
        title="Long vs Short Vowels (Obasan / Obāsan)",
        category="minimal_pairs",
        difficulty="A1",
        prompt="Hold long vowels cleanly for two full beats in コーヒー (kōhī) and おばあさん (obāsan).",
        target_phrase="おばあさんとコーヒーを飲みます。",
        focus_sounds=["vowel_length"],
        source="sample",
    )
    db.upsert_video(
        uid,
        pid,
        youtube_id="jpnStationDemo1",
        title="東京駅で乗り換える基本フレーズ (Beginner N5)",
        channel="Nihongo Slow Walk",
        duration_sec=320,
        topic_tag="Transit & Stations",
        dialect_tag="Japan (Tokyo)",
        cefr_estimate="N5",
        status="queued",
    )
    return {"cards": len(created), "drills": 2, "videos": 1}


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
        workflow="sample_tutor_turn",
        model="gemini-4-neon-medium",
        auth_mode="api_key",
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=target_usd,
    )


def seed_language_sample(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Language Lab scenario into the sample user's isolated workspace."""
    uid = str(user["id"])
    tz = "UTC"
    if request is not None:
        prefs_db = getattr(request.app.state, "suite_prefs_db", None)
        if not isinstance(prefs_db, SuitePrefsDB):
            prefs_db = SuitePrefsDB(resolve_settings_suite_prefs_db(cfg))
        suite_tz = effective_suite_tz(prefs_db.get_prefs(str(user.get("email") or "")))
        tz = resolve_request_tz(request, suite_tz=suite_tz)
    ref_today = today_in_tz(tz)
    now_utc = datetime.now(UTC)

    if scenario == "empty":
        return {"profiles": 0, "cards": 0}

    es_pid, es_counts = _seed_spanish_profile(db, uid, ref_today, now_utc)
    ja_counts = _seed_japanese_profile(db, uid, ref_today, now_utc)
    db.set_active_profile(uid, es_pid)

    counts = {
        "profiles": 2,
        "cards": es_counts["cards"] + ja_counts["cards"],
        "drills": es_counts["drills"] + ja_counts["drills"],
        "speaking_attempts": es_counts["speaking_attempts"],
        "videos": es_counts["videos"] + ja_counts["videos"],
        "proposals": es_counts["proposals"],
    }
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, uid)
        counts["usage_logs"] = 1
    return counts


def build_language_sample_provider(db: Database, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=LANGUAGE_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_language_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_language_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_language_sample_data(db, user),
    )


__all__ = [
    "LANGUAGE_SAMPLE_SCENARIOS",
    "build_language_sample_provider",
    "has_language_sample_data",
    "reset_language_sample",
    "seed_language_sample",
]
