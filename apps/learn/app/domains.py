"""Curated broad domains catalog, randomizer, and offline snack-topic seeds."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

from toolbox_core.overrides import get_override_errors, load_custom_json

DEFAULT_DOMAINS: tuple[dict[str, Any], ...] = (
    {
        "key": "history",
        "name": "History",
        "blurb": "Turning points, empires, revolutions, and forgotten worlds",
        "seeds": [
            ("The Bronze Age Collapse", "Why interconnected Mediterranean empires vanished within a single lifetime."),
            ("The Haitian Revolution", "The only successful slave uprising in history — and how it remade Atlantic politics."),
            ("The Printing Press & Pamphlet Wars", "How cheap broadsheets fractured medieval authority long before social media."),
            ("The Meiji Restoration", "How Japan transformed from feudal isolation into an industrial power in one generation."),
        ],
    },
    {
        "key": "art",
        "name": "Art & Visual Culture",
        "blurb": "Movements, painterly tricks, sculpture, and ways of seeing",
        "seeds": [
            ("Mannerism", "Why 16th-century painters stretched necks, twisted poses, and ditched Renaissance harmony."),
            ("Chiaroscuro & Tenebrism", "How Caravaggio turned theatrical shadows into an emotional spotlight."),
            ("Ukiyo-e Woodblock Prints", "How Edo-era pop art reshaped Impressionism and modern graphic design."),
            ("The Rule of Thirds & Compositional Tension", "Why off-center framing feels alive while dead-center feels monumental."),
        ],
    },
    {
        "key": "science",
        "name": "Physics & Cosmos",
        "blurb": "Forces, light, spacetime, and why reality works the way it does",
        "seeds": [
            ("Noether's Theorem", "The quiet mathematical link proving every symmetry of nature creates a conservation law."),
            ("Why the Sky Is Blue (and Sunsets Red)", "Rayleigh scattering and how wavelength geometry paints the atmosphere."),
            ("Entropy & the Arrow of Time", "Why eggs scramble but never unscramble even though microscopic laws run both ways."),
            ("Lagrange Points", "The five gravitational parking spots where spacecraft stay put between Earth and Sun."),
        ],
    },
    {
        "key": "biology",
        "name": "Biology & Nature",
        "blurb": "Evolutionary quirks, ecosystems, microbes, and living machinery",
        "seeds": [
            ("Endosymbiosis", "How an ancient cellular merger turned free-living bacteria into our mitochondria."),
            ("Mycorrhizal Networks", "How fungi trade phosphorus for sugar and wire forest roots together."),
            ("Convergent Evolution", "Why nature keeps independently reinventing wings, camera eyes, and crabs."),
            ("The Octopus Nervous System", "What distributed cognition looks like when two-thirds of your neurons live in your arms."),
        ],
    },
    {
        "key": "architecture",
        "name": "Architecture & Design",
        "blurb": "Structures, cities, typography, and how spaces shape people",
        "seeds": [
            ("The Gothic Flying Buttress", "How moving structural support outside let cathedrals replace stone walls with stained glass."),
            ("Brutalism & Béton Brut", "Why raw poured concrete began as an idealistic civic movement before becoming polarizing."),
            ("The Swiss International Typographic Style", "How grids, asymmetry, and sans-serif type invented modern information design."),
            ("Roman Concrete", "Why 2,000-year-old harbor piers grow stronger in seawater while modern concrete spalls."),
        ],
    },
    {
        "key": "philosophy",
        "name": "Philosophy & Ideas",
        "blurb": "Arguments, thought experiments, ethics, and epistemologies",
        "seeds": [
            ("Hume's Problem of Induction", "Why seeing the sun rise ten thousand times never logically proves it will rise tomorrow."),
            ("Rawls's Veil of Ignorance", "Designing a fair society without knowing who you will be born as."),
            ("Ship of Theseus", "What makes a thing the same thing once every part has been replaced."),
            ("Stoic Dichotomy of Control", "Epictetus's sharp line between what is up to us and what isn't."),
        ],
    },
    {
        "key": "music",
        "name": "Music & Sound",
        "blurb": "Harmony, tuning systems, instruments, and sonic movements",
        "seeds": [
            ("Equal Temperament Tuning", "The slight mathematical compromise that lets a piano play in every key without retuning."),
            ("The Harmonic Series", "Why a single plucked guitar string secretly rings with a whole chord of overtones."),
            ("Counterpoint & the Fugue", "How Bach wove independent melodic lines into interlocking musical architecture."),
            ("The Amen Break", "How a six-second 1969 drum solo quietly fathered hip-hop, jungle, and electronic music."),
        ],
    },
    {
        "key": "economics",
        "name": "Economics & Systems",
        "blurb": "Incentives, markets, monetary history, and institutional puzzles",
        "seeds": [
            ("The Bretton Woods System", "How 1944 anchored global currencies to gold via the dollar — and why it broke in 1971."),
            ("Akerlof's Market for Lemons", "How asymmetric information can quietly collapse an entire market."),
            ("Comparative Advantage", "Why trade still pays off even when one party is better at producing everything."),
            ("Goodhart's Law", "Why the moment a measure becomes a target, it stops being a good measure."),
        ],
    },
    {
        "key": "math",
        "name": "Math & Patterns",
        "blurb": "Paradoxes, geometry, probability, and surprising proofs",
        "seeds": [
            ("Gödel's Incompleteness Theorems", "Why any consistent formal system rich enough for arithmetic holds truths it cannot prove."),
            ("Bayes' Theorem & Base-Rate Neglect", "Why a 99% accurate test for a rare condition still yields mostly false positives."),
            ("Non-Euclidean Geometry", "What happens to triangles and parallel lines once space curves."),
            ("Cantor's Diagonal Argument", "The crisp one-page proof that some infinities are strictly larger than others."),
        ],
    },
    {
        "key": "psychology",
        "name": "Psychology & Mind",
        "blurb": "Perception, memory, bias, language, and human behavior",
        "seeds": [
            ("Predictive Processing", "The theory that perception is controlled hallucination corrected by sensory error."),
            ("The Spacing Effect & Desirable Difficulty", "Why struggling to retrieve a memory builds far stronger traces than rereading."),
            ("Split-Brain Experiments", "What severed corpus callosum studies revealed about the brain's storytelling hemisphere."),
            ("Prospect Theory & Loss Aversion", "Why losing $100 hurts roughly twice as much as gaining $100 feels good."),
        ],
    },
    {
        "key": "literature",
        "name": "Literature & Myth",
        "blurb": "Narrative craft, epics, literary movements, and linguistic roots",
        "seeds": [
            ("Free Indirect Discourse", "Jane Austen's subtle narrative camera trick that blends third-person and inner monologue."),
            ("The Oral-Formulaic Homeric Tradition", "Why the Iliad repeats 'rosy-fingered dawn' — and how bards composed live in meter."),
            ("Magical Realism", "Why Latin American fiction treated the miraculous as mundane civic news."),
            ("The Great Vowel Shift", "Why English spelling froze right before our pronunciation drifted across the map."),
        ],
    },
    {
        "key": "tech",
        "name": "Tech & Engineering",
        "blurb": "Inventions, computing foundations, cryptography, and infrastructure",
        "seeds": [
            ("Public-Key Cryptography", "How two strangers agree on a secret in plain sight using modular arithmetic."),
            ("The Jacquard Loom", "How punched cards for silk weaving inspired early programmable computing."),
            ("TCP Congestion Control", "The polite distributed algorithm that keeps the global internet from collapsing under load."),
            ("The Bessemer Process", "How blowing air through molten iron made cheap steel — and skyscrapers — possible."),
        ],
    },
    {
        "key": "politics",
        "name": "Politics & Revolutions",
        "blurb": "Statecraft, ideologies, constitutions, and social upheaval",
        "seeds": [
            ("The 1917 Russian Revolutions", "How February's collapse of the Tsar gave way to October's Bolshevik seizure of power."),
            ("The Peace of Westphalia", "How 1648's exhaustion from religious war invented modern territorial sovereignty."),
            ("Duverger's Law", "Why winner-take-all districts reliably compress politics into two dominant parties."),
            ("The Athenian Ostracism", "How ancient democracy voted once a year to exile a citizen who grew too powerful."),
        ],
    },
    {
        "key": "film",
        "name": "Film & Photography",
        "blurb": "Cinematography, editing grammar, lenses, and visual storytelling",
        "seeds": [
            ("The Kuleshov Effect", "How editing two shots together invents emotion that never existed on the actor's face."),
            ("French New Wave Jump Cuts", "How Godard broke continuity rules on a shoestring budget and modernized cinema."),
            ("Deep Focus Cinematography", "How Citizen Kane stacked foreground and background action in one crisp frame."),
            ("The Camera Obscura", "How a dark room with a pinhole taught painters perspective centuries before film."),
        ],
    },
    {
        "key": "earth",
        "name": "Earth & Climate",
        "blurb": "Plate tectonics, oceans, weather engines, and deep geological time",
        "seeds": [
            ("The Thermohaline Conveyor", "How salty, sinking North Atlantic water drives a planet-wide heat pump."),
            ("Milankovitch Cycles", "How slow wobbles in Earth's orbit pace the rise and retreat of ice ages."),
            ("The Great Oxidation Event", "When early cyanobacteria poisoned an anaerobic planet and made complex life possible."),
            ("Rain Shadow Deserts", "How a single mountain range strips ocean moisture on one side and bakes the other."),
        ],
    },
    {
        "key": "food",
        "name": "Food & Chemistry",
        "blurb": "Fermentation, flavor science, culinary history, and agricultural shifts",
        "seeds": [
            ("The Maillard Reaction", "The intricate amino-acid-and-sugar chemistry behind browned crust, coffee, and sear."),
            ("Nixtamalization", "How soaking maize in alkaline lime unlocked niacin and shaped Mesoamerican civilization."),
            ("The Columbian Exchange", "How tomatoes reached Italy, chilies reached Sichuan, and potatoes reshaped Europe."),
            ("Sourdough Symbiosis", "The quiet truce between wild yeast and lactic acid bacteria inside a starter jar."),
        ],
    },
    {
        "key": "medicine",
        "name": "Medicine & Body",
        "blurb": "Physiology, immune battles, epidemiology, and medical breakthroughs",
        "seeds": [
            ("John Snow & the 1854 Broad Street Pump", "How mapping cholera cases overturned miasma theory and launched epidemiology."),
            ("Adaptive vs. Innate Immunity", "How your body balances rapid first-responders with bespoke antibody memory."),
            ("The Circadian Master Clock", "How light-sensitive retinal cells sync hormones, body temperature, and sleep."),
            ("The Discovery of Penicillin", "How a contaminated petri dish and industrial fermentation ended the pre-antibiotic era."),
        ],
    },
    {
        "key": "geography",
        "name": "Trade & Cities",
        "blurb": "Chokepoints, urban form, maritime routes, and global networks",
        "seeds": [
            ("The Monsoon Trade Winds", "How predictable seasonal wind reversals turned the Indian Ocean into an ancient highway."),
            ("Containerization", "How Malcolm McLean's standardized steel box slashed shipping costs and remade globalization."),
            ("Haussmann's Renovation of Paris", "How boulevards, sewers, and sightlines transformed a medieval capital."),
            ("The Strait of Malacca", "Why a narrow strip of water has shaped Asian trade and naval power for a millennium."),
        ],
    },
)


def load_domains_catalog(data_dir: Path | None = None) -> list[dict[str, Any]]:
    """Return built-in domains merged with optional upgrade-safe data/custom_domains.json."""
    by_key: dict[str, dict[str, Any]] = {
        d["key"]: {
            "key": d["key"],
            "name": d["name"],
            "blurb": d["blurb"],
            "seeds": list(d["seeds"]),
            "custom": False,
        }
        for d in DEFAULT_DOMAINS
    }
    if data_dir is not None:
        raw = load_custom_json(
            data_dir,
            "custom_domains.json",
            expected_type=(dict, list),
        )
        if raw is not None:
            items = raw.get("domains") if isinstance(raw, dict) else raw
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    key = str(item.get("key") or "").strip().lower().replace(" ", "_")
                    name = str(item.get("name") or "").strip()
                    if not key or not name:
                        continue
                    seeds_raw = item.get("seeds") or []
                    seeds: list[tuple[str, str]] = []
                    for s in seeds_raw:
                        if isinstance(s, (list, tuple)) and len(s) >= 2:
                            seeds.append((str(s[0]).strip(), str(s[1]).strip()))
                    by_key[key] = {
                        "key": key,
                        "name": name,
                        "blurb": str(item.get("blurb") or "").strip(),
                        "seeds": seeds,
                        "custom": True,
                    }
    return list(by_key.values())


def build_custom_hooks(data_dir: Path | None) -> list[dict[str, Any]]:
    """Surface status of ``data/custom_domains.json`` and any other ``data/custom_*`` files."""
    if data_dir is None or not data_dir.is_dir():
        return []
    custom_domains_path = data_dir / "custom_domains.json"
    if custom_domains_path.is_file():
        load_domains_catalog(data_dir)
    errors = get_override_errors(data_dir)
    seen: set[str] = set()
    hooks: list[dict[str, Any]] = []
    try:
        for path in sorted(data_dir.iterdir()):
            name = path.name
            if name == "custom_prompt.md" or not name.startswith("custom_"):
                continue
            seen.add(name)
            err = errors.get(name, "")
            hooks.append(
                {
                    "filename": name,
                    "status": "error" if err else "ok",
                    "error": err,
                }
            )
    except OSError:
        pass
    for name, err in sorted(errors.items()):
        if name == "custom_prompt.md" or name in seen:
            continue
        hooks.append({"filename": name, "status": "error", "error": err})
    return hooks


def merge_user_domains(
    base_domains: list[dict[str, Any]],
    *,
    pinned: list[str] | None = None,
    hidden: list[str] | None = None,
    custom_domains: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Combine base domains with user-defined custom domains, pinned & hidden flags."""
    pinned_set = {str(k).strip().lower() for k in (pinned or []) if str(k).strip()}
    hidden_set = {str(k).strip().lower() for k in (hidden or []) if str(k).strip()}
    by_key: dict[str, dict[str, Any]] = {}
    for d in base_domains:
        by_key[d["key"]] = {
            **d,
            "pinned": d["key"] in pinned_set,
            "hidden": d["key"] in hidden_set,
        }
    for cd in custom_domains or []:
        if not isinstance(cd, dict):
            continue
        key = str(cd.get("key") or "").strip().lower()
        name = str(cd.get("name") or "").strip()
        if not key or not name:
            continue
        by_key[key] = {
            "key": key,
            "name": name,
            "blurb": str(cd.get("blurb") or "Custom domain").strip(),
            "seeds": [],
            "custom": True,
            "pinned": key in pinned_set,
            "hidden": key in hidden_set,
        }
    return list(by_key.values())


def pick_featured_domains(
    domains: list[dict[str, Any]],
    *,
    count: int = 8,
    seed: int | None = None,
) -> list[dict[str, Any]]:
    """Return pinned visible domains first, topped up randomly from remaining visible domains."""
    visible = [d for d in domains if not d.get("hidden")]
    if not visible:
        visible = list(domains)
    pinned = [d for d in visible if d.get("pinned")]
    unpinned = [d for d in visible if not d.get("pinned")]
    rng = random.Random(seed) if seed is not None else random.SystemRandom()
    rng.shuffle(unpinned)
    needed = max(0, count - len(pinned))
    return (pinned + unpinned[:needed])[: max(count, len(pinned))]


def fallback_topic_picks(
    domain: dict[str, Any],
    *,
    explored_titles: set[str] | None = None,
    count: int = 4,
) -> list[dict[str, str]]:
    """Deterministic fallback topic pitches when Gemini API is unavailable."""
    seen = {t.strip().lower() for t in (explored_titles or set()) if t.strip()}
    seeds = list(domain.get("seeds") or [])
    fresh = [(t, h) for (t, h) in seeds if t.strip().lower() not in seen]
    pool = fresh if len(fresh) >= min(count, len(seeds)) else seeds
    if not pool:
        name = str(domain.get("name") or "General Knowledge")
        pool = [
            (f"Foundations of {name}", f"Core mental models that unlock how {name.lower()} actually works."),
            (f"A Turning Point in {name}", f"One pivotal breakthrough that reshaped {name.lower()}."),
            (f"Hidden Patterns in {name}", "Counterintuitive dynamics insiders notice immediately."),
        ]
    out: list[dict[str, str]] = []
    for title, hook in pool[:count]:
        out.append(
            {
                "title": title,
                "hook": hook,
                "domain_key": str(domain.get("key") or "general"),
                "domain_name": str(domain.get("name") or "General"),
                "angle": "Core concept",
            }
        )
    return out
