"""Curated scenario seeders and clean reset for Radar Sample Workspace."""

from __future__ import annotations

import shutil
import sqlite3
from datetime import date, timedelta
from typing import Any

from fastapi import Request
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.proposals import normalize_proposal
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider
from toolbox_core.tz import today_in_tz

from app.config import Settings
from app.db import RadarDB
from app.routes.deps import resolve_radar_tz

RADAR_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Places map & local events",
        description="Curated Portland places with map pins, ratings, source hit-rate attribution, upcoming & past events, and a pending AI Scout proposal",
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Near budget cap",
        description="Places map & local events plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank map and events list for reviewing onboarding and empty states",
        default_role="member",
    ),
)


def _safe_user_dir_name(raw_id: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(raw_id))[:80] or "user"


def reset_radar_sample(db: RadarDB, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all places, events, advisor threads, usage rows, and workspace files owned by the sample user."""
    email = str(user["email"]).strip().lower()
    removed: dict[str, int] = {}
    with db.transaction() as conn:
        for table in (
            "events",
            "place_visits",
            "places",
            "user_preferences",
            "discover_history",
            "chat_threads",
            "usage_events",
        ):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_email = ?", (email,))
            removed[table] = cur.rowcount
        for opt_table in ("push_subscriptions", "push_preferences", "public_shares"):
            try:
                cur = conn.execute(f"DELETE FROM {opt_table} WHERE user_email = ?", (email,))
                removed[opt_table] = cur.rowcount
            except sqlite3.OperationalError:
                pass

    for raw_key in {email, str(user.get("uid") or "").strip(), str(user.get("id") or "").strip()}:
        if not raw_key:
            continue
        for candidate in (cfg.users_dir / raw_key, cfg.users_dir / _safe_user_dir_name(raw_key)):
            if candidate.is_dir():
                shutil.rmtree(candidate, ignore_errors=True)
    return removed


def has_radar_sample_data(db: RadarDB, user: dict[str, Any]) -> bool:
    email = str(user["email"]).strip().lower()
    return bool(db.list_places(email) or db.list_events(email))


def _seed_rich_radar(db: RadarDB, email: str, today: date) -> dict[str, int]:
    db.update_preferences(
        email,
        home_city="Portland",
        home_area="Eastside",
        favorite_areas=["Eastside", "Pearl District", "Hawthorne"],
        taste_notes=(
            "Love neighborhood coffee roasters, patio dining, independent cinemas and bookshops, "
            "and weekend museum exhibits or family park outings. Skip tourist traps with long queues."
        ),
    )

    # ── 12 Saved Places clustered across Portland neighborhoods ──────────────
    place_specs: tuple[dict[str, Any], ...] = (
        {
            "name": "Coava Coffee Roasters",
            "category": "Cafe & Bakery",
            "tags": ["Coffee", "Single Origin", "Espresso"],
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Buckman",
            "address": "1300 SE Grand Ave, Portland, OR 97214",
            "lat": 45.5131,
            "lng": -122.6606,
            "price_level": "$",
            "business_status": "open",
            "status": "visited",
            "rating": "Great",
            "recommended_by": "Maya",
            "notes": "Bamboo bar counter and crisp washed Ethiopian pour-overs; grab a bag of beans to bring home.",
            "log_visit_date": (today - timedelta(days=9)).isoformat(),
            "log_visit_note": "Morning cortado + cardamom pastry before a walk across the river.",
        },
        {
            "name": "Kann",
            "category": "Restaurant",
            "tags": ["Haitian", "Live Fire", "Special Occasion"],
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Buckman",
            "address": "548 SE Ash St, Portland, OR 97214",
            "lat": 45.5220,
            "lng": -122.6598,
            "price_level": "$$$",
            "business_status": "open",
            "status": "visited",
            "rating": "Great",
            "recommended_by": "Eater Portland",
            "notes": "Book 30 days ahead; hearth-roasted duck, pikliz, and plantain brioche are standouts.",
            "log_visit_date": (today - timedelta(days=26)).isoformat(),
            "log_visit_note": "Birthday dinner—every dish off the wood hearth hit.",
        },
        {
            "name": "Portland Art Museum",
            "category": "Museum & Art",
            "tags": ["Art", "Printmaking", "Rainy Day"],
            "city": "Portland",
            "area": "Westside",
            "neighborhood": "Downtown",
            "address": "1219 SW Park Ave, Portland, OR 97205",
            "lat": 45.5162,
            "lng": -122.6834,
            "price_level": "$$",
            "business_status": "open",
            "status": "visited",
            "rating": "Great",
            "recommended_by": "Atlas Obscura",
            "notes": "Calm galleries along the South Park Blocks; easy 2-hour Sunday afternoon circuit.",
            "log_visit_date": (today - timedelta(days=40)).isoformat(),
            "log_visit_note": "Loved the Pacific Northwest modernism wing.",
        },
        {
            "name": "Laurelhurst Park",
            "category": "Park & Outdoors",
            "tags": ["Family", "Picnic", "Trails"],
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Laurelhurst",
            "address": "SE Cesar E Chavez Blvd & Stark St, Portland, OR 97214",
            "lat": 45.5212,
            "lng": -122.6244,
            "price_level": "$",
            "business_status": "open",
            "status": "visited",
            "rating": "Great",
            "recommended_by": "Maya",
            "notes": "Tall Douglas firs, duck pond loop, and shady picnic lawns for relaxed weekend afternoons.",
            "log_visit_date": (today - timedelta(days=6)).isoformat(),
            "log_visit_note": "Brought coffee and sandwiches by the pond.",
        },
        {
            "name": "Powell's City of Books",
            "category": "Shop & Market",
            "tags": ["Bookshop", "Browsing", "Family"],
            "city": "Portland",
            "area": "Westside",
            "neighborhood": "Pearl District",
            "address": "1005 W Burnside St, Portland, OR 97209",
            "lat": 45.5231,
            "lng": -122.6813,
            "price_level": "$$",
            "business_status": "open",
            "status": "visited",
            "rating": "Good",
            "recommended_by": "Local Dispatch",
            "notes": "Start in the Pearl Room for used literature and staff-pick shelves.",
            "log_visit_date": (today - timedelta(days=19)).isoformat(),
            "log_visit_note": "Left with three used paperbacks and a kids' nature field guide.",
        },
        {
            "name": "Scotch Lodge",
            "category": "Bar & Nightlife",
            "tags": ["Cocktails", "Whisky", "Date Night"],
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Central Eastside",
            "address": "215 SE 9th Ave, Portland, OR 97214",
            "lat": 45.5210,
            "lng": -122.6565,
            "price_level": "$$$",
            "business_status": "open",
            "status": "visited",
            "rating": "Meh",
            "recommended_by": "Sam",
            "notes": "Great bottle list, though too loud on Friday nights for conversation.",
            "log_visit_date": (today - timedelta(days=52)).isoformat(),
            "log_visit_note": "Good drinks, cramped seating near the door.",
        },
        {
            "name": "Ken's Artisan Pizza",
            "category": "Restaurant",
            "tags": ["Pizza", "Wood-Fired", "Dinner"],
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Kerns",
            "address": "304 SE 28th Ave, Portland, OR 97214",
            "lat": 45.5205,
            "lng": -122.6368,
            "price_level": "$$",
            "business_status": "open",
            "status": "want",
            "recommended_by": "Eater Portland",
            "notes": "Arrive right at 4:45 PM opening for a walk-in booth; order the Soppressata and fennel salad.",
        },
        {
            "name": "Proud Mary Cafe",
            "category": "Cafe & Bakery",
            "tags": ["Coffee", "Brunch", "Patio"],
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Alberta Arts",
            "address": "2012 NE Alberta St, Portland, OR 97211",
            "lat": 45.5590,
            "lng": -122.6443,
            "price_level": "$$",
            "business_status": "open",
            "status": "want",
            "recommended_by": "Maya",
            "notes": "Melbourne-style espresso flights and ricotta hotcakes.",
        },
        {
            "name": "OMSI (Science Museum)",
            "category": "Museum & Art",
            "tags": ["Family", "Hands-On", "Rainy Day"],
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Central Eastside",
            "address": "1945 SE Water Ave, Portland, OR 97214",
            "lat": 45.5084,
            "lng": -122.6659,
            "price_level": "$$",
            "business_status": "open",
            "status": "want",
            "recommended_by": "Sam",
            "notes": "Planetarium shows plus riverfront science hall—ideal rainy-Sunday family outing.",
        },
        {
            "name": "Hollywood Theatre",
            "category": "Venue & Theater",
            "tags": ["35mm", "Indie Cinema", "Historic"],
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Hollywood",
            "address": "4122 NE Sandy Blvd, Portland, OR 97212",
            "lat": 45.5356,
            "lng": -122.6206,
            "price_level": "$",
            "business_status": "open",
            "status": "want",
            "recommended_by": "Local Dispatch",
            "notes": "Nonprofit repertory cinema screening 70mm restorations and classic noir series.",
        },
        {
            "name": "International Rose Test Garden",
            "category": "Park & Outdoors",
            "tags": ["Family", "Views", "Gardens"],
            "city": "Portland",
            "area": "Westside",
            "neighborhood": "Washington Park",
            "address": "400 SW Kingston Ave, Portland, OR 97205",
            "lat": 45.5190,
            "lng": -122.7056,
            "price_level": "$",
            "business_status": "open",
            "status": "want",
            "recommended_by": "Atlas Obscura",
            "notes": "Free terraced hilltop gardens with Mt. Hood views on clear mornings.",
        },
        {
            "name": "Voodoo Doughnut",
            "category": "Cafe & Bakery",
            "tags": ["Donuts", "Late Night"],
            "city": "Portland",
            "area": "Westside",
            "neighborhood": "Old Town",
            "address": "22 SW 3rd Ave, Portland, OR 97204",
            "lat": 45.5226,
            "lng": -122.6731,
            "price_level": "$",
            "business_status": "open",
            "status": "passed",
            "pass_reason": "Long tourist queue; prefer neighborhood bakeries and coffee roasters",
            "recommended_by": "Travel Blog",
        },
    )

    places_by_name: dict[str, dict[str, Any]] = {}
    for spec in place_specs:
        place, _ = db.upsert_place(email, source="manual", **spec)
        places_by_name[place["name"]] = place

    # ── 7 Local Events relative to `today` (this week, closing soon, next week, next month, past) ──
    event_specs: tuple[dict[str, Any], ...] = (
        {
            "title": "Pacific Northwest Printmaking Biennial",
            "category": "Exhibit & Art",
            "tags": ["Art", "Printmaking", "Museum"],
            "place_id": places_by_name["Portland Art Museum"]["id"],
            "venue_name": "Portland Art Museum",
            "start_date": (today - timedelta(days=14)).isoformat(),
            "end_date": (today + timedelta(days=6)).isoformat(),
            "start_time": "10:00",
            "end_time": "17:00",
            "cost_note": "$25 (Free first Thursday)",
            "status": "ticketed",
            "recommended_by": "Atlas Obscura",
            "notes": "Closing next week—pair with coffee nearby on SW Park Ave.",
        },
        {
            "title": "70mm Sci-Fi Double Feature",
            "category": "Film & Theater",
            "tags": ["70mm", "Sci-Fi", "Cinema"],
            "place_id": places_by_name["Hollywood Theatre"]["id"],
            "venue_name": "Hollywood Theatre",
            "start_date": (today + timedelta(days=3)).isoformat(),
            "start_time": "19:30",
            "ticket_deadline": (today + timedelta(days=2)).isoformat(),
            "cost_note": "$16",
            "status": "want",
            "recommended_by": "Local Dispatch",
            "notes": "Rare archival 70mm print—grab balcony seats before Thursday cutoff.",
        },
        {
            "title": "Waterfront Farmers & Makers Market",
            "category": "Festival & Market",
            "tags": ["Family", "Local Food", "Outdoors"],
            "venue_name": "Tom McCall Waterfront Park",
            "city": "Portland",
            "area": "Westside",
            "neighborhood": "Downtown",
            "lat": 45.5189,
            "lng": -122.6716,
            "start_date": (today + timedelta(days=9)).isoformat(),
            "start_time": "09:00",
            "end_time": "14:00",
            "recurrence_note": "Saturdays Apr–Oct",
            "cost_note": "Free entry",
            "status": "want",
            "recommended_by": "Maya",
            "notes": "Great Saturday morning family stroll for seasonal fruit, bread, and ceramics.",
        },
        {
            "title": "Candlelight Chamber Jazz Evening",
            "category": "Concert & Music",
            "tags": ["Jazz", "Live Music", "Acoustic"],
            "venue_name": "Alberta Rose Theatre",
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Alberta Arts",
            "lat": 45.5589,
            "lng": -122.6345,
            "start_date": (today + timedelta(days=18)).isoformat(),
            "start_time": "20:00",
            "cost_note": "$32",
            "status": "ticketed",
            "recommended_by": "Eater Portland",
            "notes": "Intimate quartet set; doors open at 7 PM.",
        },
        {
            "title": "Central Eastside Night Market Pop-Up",
            "category": "Food & Pop-up",
            "tags": ["Street Food", "Makers", "Evening"],
            "venue_name": "Alder Block Warehouse",
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Central Eastside",
            "lat": 45.5168,
            "lng": -122.6624,
            "start_date": (today + timedelta(days=34)).isoformat(),
            "end_date": (today + timedelta(days=35)).isoformat(),
            "start_time": "17:00",
            "end_time": "22:00",
            "cost_note": "$10 entry",
            "status": "want",
            "recommended_by": "Eater Portland",
            "notes": "35+ local food carts, dessert stalls, and neighborhood makers.",
        },
        {
            "title": "Spring Botanical Lantern Walk",
            "category": "Sports & Outdoors",
            "tags": ["Family", "Evening", "Gardens"],
            "venue_name": "Lan Su Chinese Garden",
            "city": "Portland",
            "area": "Westside",
            "neighborhood": "Old Town",
            "lat": 45.5256,
            "lng": -122.6731,
            "start_date": (today - timedelta(days=12)).isoformat(),
            "start_time": "18:30",
            "cost_note": "$18",
            "status": "attended",
            "rating": "Great",
            "wrapup_dismissed": True,
            "recommended_by": "Maya",
            "notes": "Magical reflections on the koi pond at dusk; worth returning next season.",
        },
        {
            "title": "Eastside Sunday Vinyl & Coffee Swap",
            "category": "Festival & Market",
            "tags": ["Records", "Coffee", "Community"],
            "venue_name": "Division Street Courtyard",
            "city": "Portland",
            "area": "Eastside",
            "neighborhood": "Division",
            "lat": 45.5048,
            "lng": -122.6299,
            "start_date": (today - timedelta(days=4)).isoformat(),
            "start_time": "11:00",
            "cost_note": "Free",
            "status": "want",
            "recommended_by": "Local Dispatch",
            "notes": "Check off whether we made it over or save for next month's pop-up.",
        },
    )

    events_created = 0
    for spec in event_specs:
        db.upsert_event(email, source="manual", **spec)
        events_created += 1

    # ── Pre-seeded AI Scout Advisor thread with a live pending proposal card ──
    thread = db.create_thread(email, title="Rainy Saturday bakery & coffee walk")
    db.append_message(
        email,
        thread["id"],
        role="user",
        content=(
            "We loved Coava Coffee and want a great neighborhood bakery in North or East Portland "
            "for a rainy Saturday morning. What should we save next?"
        ),
        auto_title=False,
    )
    pending_prop = normalize_proposal(
        {
            "action": "save_place",
            "title": 'Save "Jinju Patisserie" to Want to Go',
            "summary": "Laminated pastries, cardamom buns, and espresso in Boise-Eliot (North Williams).",
            "payload": {
                "name": "Jinju Patisserie",
                "category": "Cafe & Bakery",
                "tags": ["Bakery", "Croissants", "Espresso"],
                "city": "Portland",
                "area": "Eastside",
                "neighborhood": "Boise-Eliot",
                "address": "4063 N Williams Ave, Portland, OR 97227",
                "lat": 45.5523,
                "lng": -122.6667,
                "price_level": "$$",
                "business_status": "open",
                "status": "want",
                "recommended_by": "AI Scout",
                "notes": "Arrive before 10 AM for Kouign-Amann and seasonal fruit danishes.",
            },
            "meta": {"risk": "low"},
        }
    )
    db.append_message(
        email,
        thread["id"],
        role="assistant",
        content=(
            "Since you rated **Coava Coffee Roasters** Great and skip tourist queues, try "
            "**Jinju Patisserie** on North Williams. Their laminated pastries sell out by late morning "
            "and pair nicely with a rainy-day walk up to Alberta Arts. Apply the card below to add it "
            "to your Want to Go map."
        ),
        proposals=[pending_prop],
        model="gemini-helium",
        auto_title=False,
    )

    return {
        "places": len(places_by_name),
        "events": events_created,
        "proposals": 1,
    }


def _seed_near_cap_usage(db: RadarDB, cfg: Settings, email: str) -> None:
    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    in_tok = int(target_tokens * 0.75)
    out_tok = max(1, target_tokens - in_tok)
    db.record_usage(
        email,
        workflow="sample_scout_turn",
        model="gemini-helium",
        input_tokens=in_tok,
        output_tokens=out_tok,
        total_tokens=target_tokens,
        cost_usd=target_usd,
    )


def seed_radar_sample(
    db: RadarDB,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
    *,
    suite_prefs_db: SuitePrefsDB | None = None,
) -> dict[str, int]:
    """Seed one curated Radar scenario into the sample user's isolated workspace."""
    email = str(user["email"]).strip().lower()
    if scenario == "empty":
        return {"places": 0, "events": 0}
    tz_name = resolve_radar_tz(request, user, suite_prefs_db) if request is not None else "UTC"
    ref_today = today_in_tz(tz_name)
    counts = _seed_rich_radar(db, email, ref_today)
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, email)
        counts["usage_events"] = 1
    return counts


def build_radar_sample_provider(
    db: RadarDB,
    cfg: Settings,
    suite_prefs_db: SuitePrefsDB | None = None,
) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=RADAR_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_radar_sample(
            db,
            cfg,
            user,
            scenario,
            request,
            suite_prefs_db=suite_prefs_db,
        ),
        reset=lambda user, _request=None: reset_radar_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_radar_sample_data(db, user),
    )
