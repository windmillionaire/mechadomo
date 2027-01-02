"""Curated scenario seeders and clean reset for Picks Sample Workspace."""

from __future__ import annotations

import shutil
import sqlite3
from typing import Any

from fastapi import Request
from toolbox_core.proposals import normalize_proposal
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider

from app.config import Settings
from app.db import PicksDB

PICKS_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Books, movies & taste trails",
        description="Curated books and movies across all shelves, active nightstand/up-next titles, two taste trails, and a pending AI Curator proposal",
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Near budget cap",
        description="Books, movies & taste trails plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank library for reviewing onboarding and empty states",
        default_role="member",
    ),
)


def _safe_user_dir_name(raw_id: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(raw_id))[:80] or "user"


def reset_picks_sample(db: PicksDB, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all library items, trails, advisor threads, usage rows, and workspace files owned by the sample user."""
    email = str(user["email"]).strip().lower()
    removed: dict[str, int] = {}
    with db.transaction() as conn:
        for table in (
            "library_items",
            "trails",
            "taste_profiles",
            "advisor_threads",
            "sync_meta",
            "usage_log",
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_email = ?", (email,))
            removed[table] = cur.rowcount
        try:
            cur = conn.execute("DELETE FROM public_shares WHERE user_email = ?", (email,))
            removed["public_shares"] = cur.rowcount
        except sqlite3.OperationalError:
            pass

    for raw_key in {email, str(user.get("uid") or "").strip(), str(user.get("id") or "").strip()}:
        if not raw_key:
            continue
        for candidate in (cfg.users_dir / raw_key, cfg.users_dir / _safe_user_dir_name(raw_key)):
            if candidate.is_dir():
                shutil.rmtree(candidate, ignore_errors=True)
    return removed


def has_picks_sample_data(db: PicksDB, user: dict[str, Any]) -> bool:
    email = str(user["email"]).strip().lower()
    items, _total = db.list_items(email, limit=1)
    if items:
        return True
    return bool(db.list_trails(email, limit=1))


def _seed_rich_picks(db: PicksDB, email: str) -> dict[str, int]:
    db.set_taste_notes(
        email,
        "book",
        (
            "Drawn to atmospheric speculative fiction, literary mysteries with sharp voice, "
            "and compact novels under 350 pages. Dislike bloated trilogies or overly didactic prose."
        ),
    )
    db.set_taste_notes(
        email,
        "movie",
        (
            "Love taut neo-noir thrillers, patient character-driven dramas, and moody 1970s–2000s "
            "procedurals with strong sound design. Pass on noisy franchise spectacle."
        ),
    )

    # ── 6 Curated Books (consumed w/ ratings & notes, currently reading, want queue, passed) ──
    book_specs: tuple[dict[str, Any], ...] = (
        {
            "title": "The Left Hand of Darkness",
            "creator": "Ursula K. Le Guin",
            "release_year": 1969,
            "genres": ["Sci-Fi", "Fiction"],
            "subgenre": "Anthropological sci-fi",
            "runtime_or_pages": "304 pp.",
            "description": "An envoy navigates political intrigue and a frozen wilderness on the planet Winter.",
            "status": "consumed",
            "rating": "Great",
            "notes": "Ice-sheet crossing in the second half is unforgettable; patient, humane world-building.",
        },
        {
            "title": "The City & the City",
            "creator": "China Miéville",
            "release_year": 2009,
            "genres": ["Crime", "Sci-Fi", "Fiction"],
            "subgenre": "Surreal police procedural",
            "runtime_or_pages": "312 pp.",
            "description": "Inspector Tyador Borlú investigates a murder spanning two overlapping cities trained to unsee each other.",
            "status": "consumed",
            "rating": "Great",
            "notes": "Treats an impossible premise with deadpan noir procedural discipline.",
        },
        {
            "title": "Piranesi",
            "creator": "Susanna Clarke",
            "release_year": 2020,
            "genres": ["Fantasy", "Fiction"],
            "subgenre": "Labyrinthine mystery",
            "runtime_or_pages": "272 pp.",
            "description": "A gentle chronicler maps an endless tidal House of statues until a stranger's clues crack the silence.",
            "status": "consumed",
            "rating": "Good",
            "notes": "Wonderfully strange first half and a clean, compact arc.",
        },
        {
            "title": "Drive Your Plow Over the Bones of the Dead",
            "creator": "Olga Tokarczuk",
            "translator": "Antonia Lloyd-Jones",
            "release_year": 2009,
            "genres": ["Crime", "Fiction"],
            "subgenre": "Wintry eco-noir fable",
            "runtime_or_pages": "288 pp.",
            "description": "An eccentric caretaker in a snowbound Polish valley suspects local hunters are meeting poetic justice.",
            "status": "want",
            "notes": "Halfway through chapter 5—wry voice and brisk snowy atmosphere.",
            "_pin": (1, True),
        },
        {
            "title": "Sea of Tranquility",
            "creator": "Emily St. John Mandel",
            "release_year": 2022,
            "genres": ["Sci-Fi", "Fiction"],
            "subgenre": "Time-slip literary sci-fi",
            "runtime_or_pages": "255 pp.",
            "description": "A time traveler investigates a shared acoustic anomaly linking 1912 Vancouver Island to a moon colony.",
            "status": "want",
            "notes": "Compact weekend read queued next on the nightstand.",
            "_pin": (2, False),
        },
        {
            "title": "The Midnight Library",
            "creator": "Matt Haig",
            "release_year": 2020,
            "genres": ["Fiction", "Fantasy"],
            "subgenre": "High-concept fable",
            "runtime_or_pages": "304 pp.",
            "description": "Between life and death, a library lets a woman sample alternate lives she might have lived.",
            "status": "passed",
            "pass_reason": "Too schematic and self-help-adjacent for my taste",
        },
    )

    # ── 6 Curated Movies (consumed w/ ratings & notes, currently watching, want queue, passed) ──
    movie_specs: tuple[dict[str, Any], ...] = (
        {
            "title": "Arrival",
            "creator": "Denis Villeneuve",
            "release_year": 2016,
            "genres": ["Sci-Fi", "Drama"],
            "subgenre": "Linguistic first-contact drama",
            "runtime_or_pages": "1h 56m",
            "description": "A linguist races to decode an alien written language before global powers escalate to war.",
            "status": "consumed",
            "rating": "Great",
            "notes": "Jóhann Jóhannsson's score and the structural reveal hit even harder on rewatch.",
        },
        {
            "title": "Memories of Murder",
            "creator": "Bong Joon-ho",
            "release_year": 2003,
            "genres": ["Thriller", "Drama"],
            "subgenre": "Rain-soaked provincial procedural",
            "runtime_or_pages": "2h 11m",
            "description": "Two mismatched detectives chase a serial killer through 1980s rural South Korea.",
            "status": "consumed",
            "rating": "Great",
            "notes": "Unmatched tonal balance between dark comedy and dread; unforgettable final frame.",
        },
        {
            "title": "Aftersun",
            "creator": "Charlotte Wells",
            "release_year": 2022,
            "genres": ["Drama"],
            "subgenre": "Memory-piece character study",
            "runtime_or_pages": "1h 42m",
            "description": "A woman revisits MiniDV footage of a faded Turkish resort holiday with her young father.",
            "status": "consumed",
            "rating": "Good",
            "notes": "Subtle, observant filmmaking that lingers for days afterward.",
        },
        {
            "title": "Anatomy of a Fall",
            "creator": "Justine Triet",
            "release_year": 2023,
            "genres": ["Drama", "Thriller"],
            "subgenre": "Alpine courtroom drama",
            "runtime_or_pages": "2h 31m",
            "description": "After her husband's fatal fall at a remote chalet, a novelist faces a forensic French trial.",
            "status": "want",
            "notes": "Paused right at the courtroom audio recording scene—finishing tonight.",
            "_pin": (1, True),
        },
        {
            "title": "Thief",
            "creator": "Michael Mann",
            "release_year": 1981,
            "genres": ["Action", "Thriller"],
            "subgenre": "Neon heist neo-noir",
            "runtime_or_pages": "2h 03m",
            "description": "A disciplined Chicago safecracker takes one high-stakes syndicate job to buy a quiet life.",
            "status": "want",
            "notes": "Friday-night double feature candidate for the Tangerine Dream synth score.",
            "_pin": (2, False),
        },
        {
            "title": "The Electric State",
            "creator": "Anthony & Joe Russo",
            "release_year": 2025,
            "genres": ["Sci-Fi", "Action"],
            "subgenre": "Glossy streaming blockbuster",
            "runtime_or_pages": "2h 08m",
            "description": "An orphaned teenager crosses a retro-futuristic wasteland with a cartoon robot companion.",
            "status": "passed",
            "pass_reason": "Prefer quieter, character-driven sci-fi over big-budget CGI spectacle",
        },
    )

    items_created = 0
    for medium, specs in (("book", book_specs), ("movie", movie_specs)):
        for spec in specs:
            data = dict(spec)
            pin_info = data.pop("_pin", None)
            item, _ = db.upsert_item(email, medium=medium, source="manual", **data)
            items_created += 1
            if pin_info is not None:
                rank, in_prog = pin_info
                db.patch_item(email, item["id"], {"stack_rank": rank, "in_progress": in_prog})

    # ── 2 Branching Taste Trails (1 Book Trail + 1 Movie Trail) ──────────────
    book_trail = db.create_trail(
        email,
        medium="book",
        title="Moody Literary Mysteries & Speculative Noir",
        seed_query="Atmospheric detective stories with strong sense of place",
        seed_genre="Crime",
        refiners={"mood": "Atmospheric"},
    )
    b_step_0 = db.add_trail_step(
        email,
        book_trail["id"],
        parent_step_id="",
        depth=0,
        label="Atmospheric Mysteries",
        steer_prompt="Atmospheric detective stories with strong sense of place",
        picks=[
            {
                "medium": "book",
                "title": "The Yiddish Policemen's Union",
                "creator": "Michael Chabon",
                "release_year": 2007,
                "genres": ["Crime", "Sci-Fi", "Fiction"],
                "subgenre": "Alternate-history hardboiled noir",
                "runtime_or_pages": "411 pp.",
                "description": "A burned-out homicide detective investigates a chess prodigy's murder in a temporary Alaskan settlement.",
                "why_it_fits": "Pairs China Miéville's alternate-city world-building with sharp hardboiled wit.",
                "vibe_tags": ["Witty", "Alternate History", "Noir"],
            },
            {
                "medium": "book",
                "title": "In the Woods",
                "creator": "Tana French",
                "release_year": 2007,
                "genres": ["Crime", "Thriller"],
                "subgenre": "Psychological Dublin procedural",
                "runtime_or_pages": "429 pp.",
                "description": "A Dublin detective returns to the forest where his childhood friends vanished to solve a new murder.",
                "why_it_fits": "Deeply atmospheric voice and slow-burn psychological dread.",
                "vibe_tags": ["Foggy", "Character Study", "Unreliable Memory"],
            },
            {
                "medium": "book",
                "title": "The Shadow of the Wind",
                "creator": "Carlos Ruiz Zafón",
                "release_year": 2001,
                "genres": ["Fiction", "Crime"],
                "subgenre": "Postwar Barcelona gothic mystery",
                "runtime_or_pages": "487 pp.",
                "description": "A bookseller's son discovers a cursed novel and traces its elusive author through foggy Barcelona.",
                "why_it_fits": "Rich sense of place and labyrinthine literary puzzle energy akin to Piranesi.",
                "vibe_tags": ["Bookish", "Gothic", "Labyrinthine"],
            },
            {
                "medium": "book",
                "title": "The Name of the Rose",
                "creator": "Umberto Eco",
                "release_year": 1980,
                "genres": ["Crime", "Fiction"],
                "subgenre": "Medieval monastic detective novel",
                "runtime_or_pages": "536 pp.",
                "description": "A Franciscan friar investigates a string of suspicious deaths inside a labyrinthine abbey library.",
                "why_it_fits": "Intellectual mystery rooted in semiotics and architecture.",
                "vibe_tags": ["Cerebral", "Historical", "Library Puzzle"],
            },
        ],
        pivot_chips=["More speculative edge", "Shorter under 300 pp.", "Colder winter setting"],
        excluded_titles=[
            "The Yiddish Policemen's Union",
            "In the Woods",
            "The Shadow of the Wind",
            "The Name of the Rose",
        ],
        model_used="gemini-helium",
    )
    db.add_trail_step(
        email,
        book_trail["id"],
        parent_step_id=b_step_0["id"],
        depth=1,
        label="Bleaker & More Speculative",
        steer_prompt="Push toward darker sci-fi noir with tight procedural pacing",
        anchor_title="The Yiddish Policemen's Union",
        anchor_creator="Michael Chabon",
        picks=[
            {
                "medium": "book",
                "title": "The Gone World",
                "creator": "Tom Sweterlitsch",
                "release_year": 2018,
                "genres": ["Sci-Fi", "Crime", "Thriller"],
                "subgenre": "Time-travel investigative noir",
                "runtime_or_pages": "383 pp.",
                "description": "An NCIS agent uses deep-time jumps to solve a brutal murder tied to a looming cosmic terminus.",
                "why_it_fits": "Combines procedural rigor with haunting speculative stakes.",
                "vibe_tags": ["Bleak", "Time Travel", "Procedural"],
            },
            {
                "medium": "book",
                "title": "A Memory Called Empire",
                "creator": "Arkady Martine",
                "release_year": 2019,
                "genres": ["Sci-Fi", "Crime"],
                "subgenre": "Diplomatic space-opera mystery",
                "runtime_or_pages": "462 pp.",
                "description": "A newly arrived ambassador investigates her predecessor's suspicious death in an imperial capital.",
                "why_it_fits": "Echoes Ursula K. Le Guin's fascination with language, culture, and diplomacy.",
                "vibe_tags": ["Linguistic", "Political Intrigue", "Lush"],
            },
            {
                "medium": "book",
                "title": "Annihilation",
                "creator": "Jeff VanderMeer",
                "release_year": 2014,
                "genres": ["Sci-Fi", "Horror"],
                "subgenre": "Ecological weird fiction",
                "runtime_or_pages": "195 pp.",
                "description": "A biologist joins the twelfth expedition into a quarantined coastal zone rewriting local nature.",
                "why_it_fits": "Razor-sharp, eerie, and easily finished in one sitting.",
                "vibe_tags": ["Compact", "Uncanny", "Hypnotic"],
            },
            {
                "medium": "book",
                "title": "Gnomon",
                "creator": "Nick Harkaway",
                "release_year": 2017,
                "genres": ["Sci-Fi", "Crime"],
                "subgenre": "Surveillance-state puzzle noir",
                "runtime_or_pages": "688 pp.",
                "description": "An inspector probes an interrogation death inside a transparent future Britain via fractured nested memories.",
                "why_it_fits": "Ambitious formal puzzle for readers who loved Miéville's world-building.",
                "vibe_tags": ["Nested", "Surveillance", "Cerebral"],
            },
        ],
        pivot_chips=["Under 250 pages", "Translated European noir", "Warmer human focus"],
        excluded_titles=[
            "The Yiddish Policemen's Union",
            "In the Woods",
            "The Shadow of the Wind",
            "The Name of the Rose",
            "The Gone World",
            "A Memory Called Empire",
            "Annihilation",
            "Gnomon",
        ],
        model_used="gemini-helium",
    )

    movie_trail = db.create_trail(
        email,
        medium="movie",
        title="Paranoid 1970s–90s Thrillers & Nocturnal Noir",
        seed_query="Taut character-driven thrillers with standout sound design",
        seed_genre="Thriller",
        refiners={"length": "Under 2h", "familiarity": "Deep Cuts"},
    )
    m_step_0 = db.add_trail_step(
        email,
        movie_trail["id"],
        parent_step_id="",
        depth=0,
        label="Paranoid Thrillers",
        steer_prompt="Taut character-driven thrillers with standout sound design",
        picks=[
            {
                "medium": "movie",
                "title": "The Conversation",
                "creator": "Francis Ford Coppola",
                "release_year": 1974,
                "genres": ["Thriller", "Drama"],
                "subgenre": "Surveillance paranoia study",
                "runtime_or_pages": "1h 53m",
                "description": "A secretive audio surveillance expert suspects the couple he recorded in Union Square are in danger.",
                "why_it_fits": "Masterclass in sound design and quiet psychological unraveling.",
                "vibe_tags": ["Sound Design", "1970s", "Slow Burn"],
            },
            {
                "medium": "movie",
                "title": "Blow Out",
                "creator": "Brian De Palma",
                "release_year": 1981,
                "genres": ["Thriller"],
                "subgenre": "Conspiracy audio thriller",
                "runtime_or_pages": "1h 48m",
                "description": "A movie sound effects recordist accidentally captures a fatal car crash that sounds like an assassination.",
                "why_it_fits": "Propulsive suspense with rich nocturnal cinematography.",
                "vibe_tags": ["Taut", "Nocturnal", "Conspiracy"],
            },
            {
                "medium": "movie",
                "title": "Klute",
                "creator": "Alan J. Pakula",
                "release_year": 1971,
                "genres": ["Thriller", "Drama"],
                "subgenre": "New York character-driven neo-noir",
                "runtime_or_pages": "1h 54m",
                "description": "A quiet detective searches for a missing executive alongside a sharp, guarded Manhattan call girl.",
                "why_it_fits": "Gordon Willis shadows and a deeply human central performance.",
                "vibe_tags": ["Moody", "Character-Driven", "70s NYC"],
            },
            {
                "medium": "movie",
                "title": "Cure",
                "creator": "Kiyoshi Kurosawa",
                "release_year": 1997,
                "genres": ["Thriller", "Horror"],
                "subgenre": "Hypnotic Japanese procedural",
                "runtime_or_pages": "1h 51m",
                "description": "A Tokyo detective traces a wave of baffling identical murders to an amnesiac drifter.",
                "why_it_fits": "Direct tonal kin to Memories of Murder—eerie, spare, and unforgettable.",
                "vibe_tags": ["Haunting", "Procedural", "Minimalist"],
            },
        ],
        pivot_chips=["More rain-soaked procedurals", "French & European noir", "Crisp under 100 min"],
        excluded_titles=["The Conversation", "Blow Out", "Klute", "Cure"],
        model_used="gemini-helium",
    )
    db.add_trail_step(
        email,
        movie_trail["id"],
        parent_step_id=m_step_0["id"],
        depth=1,
        label="Spare & Nocturnal",
        steer_prompt="Leaner, cooler nocturnal crime films with minimal dialogue",
        anchor_title="Cure",
        anchor_creator="Kiyoshi Kurosawa",
        picks=[
            {
                "medium": "movie",
                "title": "Le Samouraï",
                "creator": "Jean-Pierre Melville",
                "release_year": 1967,
                "genres": ["Thriller", "Drama"],
                "subgenre": "Cool Parisian hitman noir",
                "runtime_or_pages": "1h 45m",
                "description": "After a witness spots him leaving a nightclub hit, a methodical contract killer plays cat-and-mouse with police.",
                "why_it_fits": "Precision craft and icy restraint that directly inspired Thief.",
                "vibe_tags": ["Minimalist", "Parisian", "Stylish"],
            },
            {
                "medium": "movie",
                "title": "Blood Simple",
                "creator": "Joel Coen",
                "release_year": 1984,
                "genres": ["Thriller", "Drama"],
                "subgenre": "Sun-baked Texas neo-noir",
                "runtime_or_pages": "1h 39m",
                "description": "A jealous bar owner hires a sleazy private eye, triggering a chain of dark comic miscalculations.",
                "why_it_fits": "Tight under-100-minute clockwork suspense.",
                "vibe_tags": ["Clockwork Plot", "Dark Humor", "Neo-Noir"],
            },
            {
                "medium": "movie",
                "title": "Deep Cover",
                "creator": "Bill Duke",
                "release_year": 1992,
                "genres": ["Thriller", "Action"],
                "subgenre": "Undercover LA neo-noir",
                "runtime_or_pages": "1h 47m",
                "description": "A principled patrol officer goes deep undercover in Los Angeles and feels the mask begin to stick.",
                "why_it_fits": "Sharp moral tension and moody early-90s cinematography.",
                "vibe_tags": ["Undercover", "90s Noir", "Morally Complex"],
            },
            {
                "medium": "movie",
                "title": "Ghost Dog: The Way of the Samurai",
                "creator": "Jim Jarmusch",
                "release_year": 1999,
                "genres": ["Drama", "Thriller"],
                "subgenre": "Deadpan urban hitman noir",
                "runtime_or_pages": "1h 56m",
                "description": "A solitary Jersey City contract killer guided by the Hagakure becomes a target when a mob hit goes sideways.",
                "why_it_fits": "Direct spiritual heir to Le Samouraï with hypnotic RZA beats and deadpan cool.",
                "vibe_tags": ["Minimalist", "1990s", "Atmospheric"],
            },
        ],
        pivot_chips=["Heist classics", "Sci-fi mysteries", "More 1990s gems"],
        excluded_titles=[
            "The Conversation",
            "Blow Out",
            "Klute",
            "Cure",
            "Le Samouraï",
            "Blood Simple",
            "Deep Cover",
            "Ghost Dog: The Way of the Samurai",
        ],
        model_used="gemini-helium",
    )

    # ── Pre-seeded AI Picks Advisor thread with a live pending proposal card ──
    thread = db.create_advisor_thread(email, medium="book", title="Rainy-weekend sci-fi noir pick")
    db.append_advisor_message(
        thread["id"],
        role="user",
        content=(
            "I loved The Left Hand of Darkness and The City & the City. "
            "Can you recommend one investigative sci-fi novel to queue next?"
        ),
    )
    pending_prop = normalize_proposal(
        {
            "action": "save_want",
            "title": 'Save "The Gone World" to Library',
            "summary": "Time-travel investigative noir combining procedural grit with big speculative ideas.",
            "payload": {
                "medium": "book",
                "title": "The Gone World",
                "creator": "Tom Sweterlitsch",
                "release_year": 2018,
                "genres": ["Sci-Fi", "Crime", "Thriller"],
                "subgenre": "Time-travel investigative noir",
                "runtime_or_pages": "383 pp.",
                "description": "An NCIS agent investigates a Navy SEAL's missing family across branching possible futures.",
                "notes": "Suggested by AI Curator to bridge Miéville procedural tension and Le Guin depth.",
            },
            "meta": {"risk": "low"},
        }
    )
    db.append_advisor_message(
        thread["id"],
        role="assistant",
        content=(
            "Given how strongly **The City & the City** and **The Left Hand of Darkness** landed for you, "
            "try **The Gone World** by Tom Sweterlitsch (2018). It treats deep-time travel with the "
            "same deadpan investigative rigor as Miéville while keeping the emotional stakes taut. "
            "Apply the card below to queue it in your Library."
        ),
        proposals=[pending_prop],
        model_used="gemini-helium",
    )

    return {
        "library_items": items_created,
        "trails": 2,
        "proposals": 1,
    }


def _seed_near_cap_usage(db: PicksDB, cfg: Settings, email: str) -> None:
    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    in_tok = int(target_tokens * 0.75)
    out_tok = max(1, target_tokens - in_tok)
    db.record_usage(
        email,
        workflow="sample_explore_turn",
        model="gemini-helium",
        auth_mode="api_key",
        input_tokens=in_tok,
        output_tokens=out_tok,
        total_tokens=target_tokens,
        cost_usd=target_usd,
    )


def seed_picks_sample(
    db: PicksDB,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    _request: Request | None = None,
) -> dict[str, int]:
    """Seed one curated Picks scenario into the sample user's isolated workspace."""
    email = str(user["email"]).strip().lower()
    if scenario == "empty":
        return {"library_items": 0}
    counts = _seed_rich_picks(db, email)
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, email)
        counts["usage_events"] = 1
    return counts


def build_picks_sample_provider(db: PicksDB, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=PICKS_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_picks_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_picks_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_picks_sample_data(db, user),
    )
