"""Curated starter language profiles, starter decks, drills, and placement checks."""

from __future__ import annotations

from datetime import date
from typing import Any


def _next_july_iso() -> str:
    today = date.today()
    year = today.year if today.month < 7 else today.year + 1
    return f"{year}-07-01"


PRESET_CATALOG: dict[str, dict[str, Any]] = {
    "spanish_travel": {
        "key": "spanish_travel",
        "title": "General Travel Spanish",
        "tagline": "Everyday travel Spanish for dining, transit, shopping, and conversation.",
        "profile": {
            "name": "Spanish — General Travel",
            "target_lang": "es",
            "spoken_dialect": "es-MX",
            "listening_dialect": "es-MX",
            "secondary_lang": "",
            "cefr_level": "A2",
            "goal_title": "Travel Fluency",
            "goal_date": "",
            "interests": [
                "cafés & local restaurants",
                "transit & asking directions",
                "markets & shopping",
                "everyday conversation",
            ],
            "notes": (
                "Focus on crisp Spanish vowels, single-tap r vs rolled rr, practical travel phrasing, "
                "and comfortable real-time listening and speaking."
            ),
            "daily_new_limit": 12,
        },
        "youtube_queries": [
            {"topic": "Travel & Everyday", "query": "comprehensible input spanish intermediate travel", "region": "MX", "lang": "es"},
            {"topic": "Cafés & Food", "query": "como pedir comida en un restaurante español vlog", "region": "MX", "lang": "es"},
            {"topic": "Directions & Transit", "query": "frases utiles para viajar transporte español", "region": "MX", "lang": "es"},
        ],
    },
    "spanish_general": {
        "key": "spanish_general",
        "title": "Everyday Conversational Spanish",
        "tagline": "Build smooth everyday Latin American Spanish speaking confidence and listening speed.",
        "profile": {
            "name": "Everyday Spanish",
            "target_lang": "es",
            "spoken_dialect": "es-MX",
            "listening_dialect": "es-MX",
            "secondary_lang": "",
            "cefr_level": "A2",
            "goal_title": "Conversational Fluency",
            "goal_date": "",
            "interests": ["food & cooking", "travel vlogs", "everyday conversation"],
            "notes": "Focus on clear vowels, natural phrasing, and comfortable real-time conversation.",
            "daily_new_limit": 12,
        },
        "youtube_queries": [
            {"topic": "Everyday Conversation", "query": "comprehensible input spanish intermediate mexico", "region": "MX", "lang": "es"},
            {"topic": "Food & Culture", "query": "comida callejera Mexico vlog español", "region": "MX", "lang": "es"},
        ],
    },
    "french_travel": {
        "key": "french_travel",
        "title": "French for Travel",
        "tagline": "Natural café, transit, hotel, and shopping phrasing with liaison & nasal-vowel coaching.",
        "profile": {
            "name": "French — Travel",
            "target_lang": "fr",
            "spoken_dialect": "fr-FR",
            "listening_dialect": "fr-FR",
            "secondary_lang": "",
            "cefr_level": "A2",
            "goal_title": "France Trip",
            "goal_date": "",
            "interests": ["boulangeries & bistros", "neighborhood walks", "everyday French"],
            "notes": "Focus on French u vs ou, nasal vowels, polite openings (Bonjour / Excusez-moi), and listening to casual contractions.",
            "daily_new_limit": 10,
        },
        "youtube_queries": [
            {"topic": "Everyday French", "query": "french comprehensible input intermediate paris vlog", "region": "FR", "lang": "fr"},
            {"topic": "Boulangerie & Dining", "query": "commander au cafe restaurant en francais vlog", "region": "FR", "lang": "fr"},
        ],
    },
    "japanese_travel": {
        "key": "japanese_travel",
        "title": "Japanese for Travel",
        "tagline": "Polite everyday dining, transit, convenience stores, and pitch-accent / vowel-length awareness.",
        "profile": {
            "name": "Japanese — Travel",
            "target_lang": "ja",
            "spoken_dialect": "ja-JP",
            "listening_dialect": "ja-JP",
            "secondary_lang": "",
            "cefr_level": "A1",
            "goal_title": "Japan Trip",
            "goal_date": "",
            "interests": ["food & cafés", "trains & neighborhoods", "daily life"],
            "notes": "Focus on crisp vowel length (obasan vs obaasan), natural polite endings (-masu/-desu), and listening to station/shop phrases.",
            "daily_new_limit": 10,
        },
        "youtube_queries": [
            {"topic": "Japan Everyday", "query": "comprehensible japanese beginner travel tokyo", "region": "JP", "lang": "ja"},
            {"topic": "Dining & Shops", "query": "japanese restaurant convenience store phrases vlog", "region": "JP", "lang": "ja"},
        ],
    },
    "barcelona_from_mx": {
        "key": "barcelona_from_mx",
        "title": "Barcelona Trip (Latin American to Spain Spanish)",
        "tagline": "Keep natural Latin American Spanish; train your Spain ear, tapas/transit fluency, and survival Catalan signs.",
        "profile": {
            "name": "Spanish — Barcelona Trip",
            "target_lang": "es",
            "spoken_dialect": "es-MX",
            "listening_dialect": "es-ES",
            "secondary_lang": "ca",
            "cefr_level": "A2",
            "goal_title": "Barcelona Trip",
            "goal_date": _next_july_iso(),
            "interests": [
                "Barcelona food & tapas",
                "Gràcia & El Born neighborhood walks",
                "Markets, bakeries & cafés",
                "Day trips (Girona, Montserrat, Costa Brava)",
            ],
            "notes": (
                "Keep natural Mexican/neutral Latin American pronunciation "
                "(seseo & ustedes are completely fine in Barcelona — do NOT force Castilian distinción). "
                "Focus on crisp vowels, single-tap r vs rolled rr, real-speed Spain listening comprehension "
                "(vosotros recognition + Spain vocab swaps), and survival Catalan signs/greetings."
            ),
            "daily_new_limit": 12,
        },
        "youtube_queries": [
            {"topic": "Food & Tapas", "query": "como pedir tapas en Barcelona vlog español", "region": "ES", "lang": "es"},
            {"topic": "Neighborhoods", "query": "paseo por Barcelona Gracia El Born español", "region": "ES", "lang": "es"},
            {"topic": "Comprehensible Input (Spain)", "query": "Spanish comprehensible input Spain intermediate Barcelona", "region": "ES", "lang": "es"},
            {"topic": "Transit & Everyday", "query": "consejos metro tren Barcelona en español", "region": "ES", "lang": "es"},
        ],
    },
}


SPANISH_TRAVEL_STARTER_CARDS: list[dict[str, Any]] = [
    # ── Deck 1: Cafés & Dining ──
    {
        "deck": "Cafés & Dining",
        "card_type": "speak",
        "front": "Order an iced coffee to go politely at a café",
        "back": "Hola, ¿me das un café con hielo para llevar, por favor?",
        "example": "Buenos días, ¿me das un café con hielo para llevar, por favor?",
        "notes": "'¿Me das...?' or '¿Me puede dar...?' works naturally across Latin America; keep vowels crisp and un-glided.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Cafés & Dining",
        "card_type": "speak",
        "front": "Ask for a table for two outside",
        "back": "Buenas tardes, ¿tienen mesa para dos afuera?",
        "example": "Hola, buenas tardes — ¿tienen mesa para dos en la terraza?",
        "notes": "Keep the stress clean on 'te-RRA-za' and use a light single-tap 'r' in 'para'.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Cafés & Dining",
        "card_type": "speak",
        "front": "Ask the server what dish they recommend today",
        "back": "¿Qué nos recomienda de la carta hoy?",
        "example": "Es nuestra primera vez aquí — ¿qué nos recomienda pedir hoy?",
        "notes": "'La carta' or 'el menú' both mean menu; 'recomienda' (usted) or 'recomiendas' (tú) both sound polite.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Cafés & Dining",
        "card_type": "cloze",
        "front": "Complete: «Disculpa, ¿este plato ___ nueces o mariscos?» (Does this dish contain nuts or shellfish?)",
        "back": "lleva — «Disculpa, ¿este plato lleva nueces o mariscos?»",
        "example": "Perdón, soy alérgico — ¿la salsa lleva cacahuates o nueces?",
        "notes": "'Llevar' or 'tener' are the everyday verbs for asking what ingredients are in a dish.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Cafés & Dining",
        "card_type": "recall",
        "front": "Ask for still water vs. sparkling water",
        "back": "Agua natural (sin gas) / Agua mineral (con gas)",
        "example": "¿Nos puede traer una botella de agua sin gas y otra con gas, por favor?",
        "notes": "Asking 'sin gas' vs 'con gas' is understood everywhere in the Spanish-speaking world.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Cafés & Dining",
        "card_type": "speak",
        "front": "Say everything was delicious and ask for the check",
        "back": "Todo estuvo riquísimo. Cuando pueda, ¿nos trae la cuenta, por favor?",
        "example": "Todo estuvo riquísimo, muchas gracias. ¿Se puede pagar con tarjeta?",
        "notes": "Notice pure Spanish vowels in 'riquísimo' (ree-KEE-see-mo) without letting the final '-o' slide into '-ow'.",
        "voice_dialect": "es-MX",
    },
    # ── Deck 2: Transit & Directions ──
    {
        "deck": "Transit & Directions",
        "card_type": "speak",
        "front": "Ask someone politely to repeat more slowly",
        "back": "Disculpa, ¿me lo puedes repetir un poco más despacio?",
        "example": "Perdón, estoy practicando español — ¿me lo puedes repetir más despacio?",
        "notes": "Your #1 conversation lifeline! Roll the initial 'r' in 'repetir' and tap the final 'r' lightly.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "speak",
        "front": "Ask how to get to the nearest metro or bus station",
        "back": "Disculpe, ¿cómo llego a la estación de metro más cercana?",
        "example": "Disculpe, ¿la estación de metro queda muy lejos caminando?",
        "notes": "'¿Cómo llego a...?' (How do I get to...?) and '¿Queda cerca?' (Is it close?) are high-mileage travel phrases.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "listen",
        "front": "A local says: «Sigue derecho dos cuadras y dobla a la izquierda.»",
        "back": "Go straight two blocks and turn left.",
        "example": "Sigue derecho hasta el semáforo y luego dobla a la izquierda.",
        "notes": "Listen for 'derecho' (straight), 'a la derecha' (to the right), and 'a la izquierda' (to the left).",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "cloze",
        "front": "Complete: «¿Cuánto ___ el autobús desde aquí hasta el centro?» (How long does the bus take?)",
        "back": "tarda — «¿Cuánto tarda el autobús desde aquí hasta el centro?»",
        "example": "¿Cuánto tarda en llegar el próximo tren?",
        "notes": "'Tardar' is the standard verb for how long a trip or wait takes.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "speak",
        "front": "Check in at a hotel and ask to leave luggage early",
        "back": "Hola, tenemos una reserva a nombre de... ¿Podríamos dejar las maletas aquí?",
        "example": "Llegamos un poco temprano — ¿podríamos dejar las maletas hasta la hora del check-in?",
        "notes": "Conditional '¿Podríamos...?' sounds warm and polite everywhere.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "recall",
        "front": "Ask for two round-trip tickets and the departure platform",
        "back": "Dos boletos de ida y vuelta, por favor. ¿De qué andén sale?",
        "example": "¿A qué hora sale el próximo tren y de qué andén?",
        "notes": "In Spain you'll hear 'billetes' instead of 'boletos'; 'ida y vuelta' (round trip) is universal.",
        "voice_dialect": "es-MX",
    },
    # ── Deck 3: Shopping & Everyday ──
    {
        "deck": "Shopping & Everyday",
        "card_type": "speak",
        "front": "Ask how much something costs and whether they take cards",
        "back": "Disculpa, ¿cuánto cuesta esto? ¿Aceptan tarjeta?",
        "example": "Me gusta este — ¿cuánto cuesta y aceptan tarjeta o solo efectivo?",
        "notes": "'Efectivo' = cash; 'tarjeta' = credit/debit card.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Shopping & Everyday",
        "card_type": "speak",
        "front": "Ask if a shop has a different size or color",
        "back": "¿Tienen esto en otra talla o en otro color?",
        "example": "Disculpe, ¿me puedo probar esta chaqueta en talla mediana?",
        "notes": "'¿Me lo/la puedo probar?' = May I try it on?",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Shopping & Everyday",
        "card_type": "recall",
        "front": "Ask what time a shop or museum closes today",
        "back": "Disculpa, ¿a qué hora cierran hoy?",
        "example": "¿Abren los domingos o solo de lunes a sábado?",
        "notes": "Short, natural question for markets, pharmacies, and museums.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Shopping & Everyday",
        "card_type": "speak",
        "front": "Say you're just browsing politely",
        "back": "Solo estoy mirando, gracias. Si necesito algo le aviso.",
        "example": "Muchas gracias, por ahora solo estoy viendo.",
        "notes": "Friendly response when a shopkeeper asks '¿En qué le puedo ayudar?'.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Shopping & Everyday",
        "card_type": "listen",
        "front": "A cashier asks: «¿Necesita bolsa o factura, o así está bien?»",
        "back": "Do you need a bag or an itemized receipt, or is it fine like this?",
        "example": "No, así está bien, muchas gracias.",
        "notes": "'Así está bien' ('It's fine as is') is one of the most useful everyday replies at counters.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Shopping & Everyday",
        "card_type": "speak",
        "front": "Politely fix a small mix-up in your order",
        "back": "Disculpa, creo que pedimos agua sin gas, no con gas.",
        "example": "Perdón, creo que hubo un pequeño error con el pedido.",
        "notes": "'Creo que...' softens corrections so the tone stays warm and relaxed.",
        "voice_dialect": "es-MX",
    },
]


SPANISH_TRAVEL_STARTER_DRILLS: list[dict[str, Any]] = [
    {
        "title": "Neighborhood Café Morning Order",
        "category": "scenario",
        "difficulty": "A2",
        "prompt": (
            "You walk into a busy neighborhood café at 9am. Greet the barista, ask what pastry is fresh "
            "today, order two pastries and an iced coffee to go, and ask if you can pay by card."
        ),
        "target_phrase": "Buenos días, ¿qué pan tienen recién hecho hoy? ¿Me das dos croissants y un café con hielo para llevar, por favor? ¿Se puede pagar con tarjeta?",
        "focus_sounds": ["pure_vowels", "single_tap_r", "natural_rhythm"],
    },
    {
        "title": "Asking for Directions & Transit",
        "category": "scenario",
        "difficulty": "A2",
        "prompt": (
            "You are heading to the central market and aren't sure which bus or metro line to take. "
            "Ask a local how to get there, how long it takes, and confirm the stop name."
        ),
        "target_phrase": "Disculpe, ¿cómo llego al mercado central desde aquí? ¿Cuánto tarda el metro y en qué estación tengo que bajar?",
        "focus_sounds": ["single_tap_r", "word_stress", "pure_vowels"],
    },
    {
        "title": "Hotel Early Arrival & Local Tip",
        "category": "scenario",
        "difficulty": "A2",
        "prompt": (
            "You arrive at your hotel before check-in. Say you have a reservation for four nights, "
            "ask if you can store your suitcases, and ask for a good nearby lunch spot."
        ),
        "target_phrase": "Hola, tenemos una reserva para cuatro noches. Llegamos un poco temprano — ¿podríamos dejar las maletas aquí? Y por cierto, ¿nos recomiendan un buen lugar para comer por aquí cerca?",
        "focus_sounds": ["single_tap_r", "conditional_polite", "pure_vowels"],
    },
    {
        "title": "Minimal Pairs: Single-Tap R vs. Rolled RR & Vowels",
        "category": "minimal_pairs",
        "difficulty": "All Levels",
        "prompt": (
            "Read these pairs cleanly with crisp Spanish vowels (no English '-ow/-ey' glide) and a clear "
            "contrast between tapped 'r' and rolled 'rr': pero / perro · caro / carro · para / parra · hablo / habló."
        ),
        "target_phrase": "Pero, perro. Caro, carro. Para, parra. Hablo, habló.",
        "focus_sounds": ["single_tap_r", "rolled_rr", "word_stress", "pure_vowels"],
    },
    {
        "title": "Recovery & Small Talk (Zero-Freeze Drill)",
        "category": "scenario",
        "difficulty": "B1",
        "prompt": (
            "A local speaks rapidly and you only catch half of it. Politely ask them to repeat more "
            "slowly, explain you're visiting and practicing your Spanish, and ask for their favorite "
            "neighborhood spot."
        ),
        "target_phrase": "Disculpa, ¿me lo puedes repetir un poco más despacio? Estamos de visita y estoy practicando mi español. ¿Cuál es tu lugar favorito por este barrio?",
        "focus_sounds": ["natural_rhythm", "pure_vowels", "rolled_rr"],
    },
]


FRENCH_STARTER_CARDS: list[dict[str, Any]] = [
    # ── Deck 1: Café & Boulangerie ──
    {
        "deck": "Café & Boulangerie",
        "card_type": "speak",
        "front": "Greet warmly and order a croissant and a coffee to go",
        "back": "Bonjour ! Je voudrais un croissant et un café à emporter, s'il vous plaît.",
        "example": "Bonjour madame, je voudrais un croissant et un café à emporter, s'il vous plaît.",
        "notes": "Always open with 'Bonjour' in France before making any request.",
        "voice_dialect": "fr-FR",
    },
    {
        "deck": "Café & Boulangerie",
        "card_type": "speak",
        "front": "Ask for a table for two on the terrace",
        "back": "Bonjour, auriez-vous une table pour deux en terrasse ?",
        "example": "Bonsoir, nous sommes deux — est-ce qu'il y a de la place en terrasse ?",
        "notes": "Notice the nasal vowel in 'en' and smooth rhythm in 'pour deux'.",
        "voice_dialect": "fr-FR",
    },
    {
        "deck": "Café & Boulangerie",
        "card_type": "speak",
        "front": "Ask for a carafe of tap water at a restaurant",
        "back": "Est-ce qu'on pourrait avoir une carafe d'eau, s'il vous plaît ?",
        "example": "Une carafe d'eau et un peu de pain, s'il vous plaît.",
        "notes": "'Une carafe d'eau' is free tap water at French restaurants.",
        "voice_dialect": "fr-FR",
    },
    {
        "deck": "Café & Boulangerie",
        "card_type": "speak",
        "front": "Ask for the check politely and pay by card",
        "back": "L'addition, s'il vous plaît. Je peux payer par carte ?",
        "example": "Excusez-moi, est-ce qu'on pourrait avoir l'addition, s'il vous plaît ?",
        "notes": "Keep the French 'u' rounded in 'excusez-moi'.",
        "voice_dialect": "fr-FR",
    },
    # ── Deck 2: Transit & Directions ──
    {
        "deck": "Transit & Directions",
        "card_type": "speak",
        "front": "Ask someone to repeat a little more slowly",
        "back": "Pardon, vous pouvez répéter un peu plus lentement ?",
        "example": "Excusez-moi, j'apprends le français — vous pouvez répéter plus lentement, s'il vous plaît ?",
        "notes": "Practice the nasal vowels in 'un' and 'lentement'.",
        "voice_dialect": "fr-FR",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "speak",
        "front": "Ask which metro line goes toward the museum",
        "back": "Excusez-moi, quelle ligne de métro va vers le musée ?",
        "example": "Pardon, est-ce que c'est bien la bonne direction pour le Louvre ?",
        "notes": "Watch the crisp 'u' sound in 'musée' vs 'ou' in 'Louvre'.",
        "voice_dialect": "fr-FR",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "listen",
        "front": "A local says: « Continuez tout droit, puis tournez à gauche au feu. »",
        "back": "Keep going straight, then turn left at the traffic light.",
        "example": "C'est à cinq minutes à pied, juste après le feu rouge.",
        "notes": "'Tout droit' = straight ahead; 'à gauche' = left; 'à droite' = right.",
        "voice_dialect": "fr-FR",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "speak",
        "front": "Check in at a hotel and ask to leave luggage",
        "back": "Bonjour, j'ai une réservation au nom de... On peut laisser nos valises ici ?",
        "example": "Nous sommes arrivés un peu tôt — est-ce qu'on peut laisser nos valises jusqu'à 15 heures ?",
        "notes": "Polite everyday phrasing using 'on peut...' (casual-polite 'can we').",
        "voice_dialect": "fr-FR",
    },
    # ── Deck 3: Shopping & Everyday ──
    {
        "deck": "Shopping & Everyday",
        "card_type": "speak",
        "front": "Say you are just looking politely in a shop",
        "back": "Je regarde simplement, merci beaucoup.",
        "example": "Bonjour ! Je regarde simplement, merci.",
        "notes": "Always greet with 'Bonjour' when entering even a small boutique.",
        "voice_dialect": "fr-FR",
    },
    {
        "deck": "Shopping & Everyday",
        "card_type": "recall",
        "front": "Ask how much an item costs and what time the shop closes",
        "back": "C'est combien ? / Vous fermez à quelle heure ?",
        "example": "Excusez-moi, c'est combien cette baguette ? Et vous fermez à quelle heure ce soir ?",
        "notes": "'C'est combien ?' is the crisp, natural way to ask prices.",
        "voice_dialect": "fr-FR",
    },
    {
        "deck": "Shopping & Everyday",
        "card_type": "cloze",
        "front": "Complete: « Est-ce que ce plat ___ des noix ? » (Does this dish contain nuts?)",
        "back": "contient — « Est-ce que ce plat contient des noix ? »",
        "example": "Pardon, je suis allergique — est-ce que la sauce contient des arachides ?",
        "notes": "Useful allergy question in bistros and bakeries.",
        "voice_dialect": "fr-FR",
    },
    {
        "deck": "Shopping & Everyday",
        "card_type": "listen",
        "front": "A cashier asks: « Vous voulez un sac ou le ticket ? »",
        "back": "Would you like a bag or the receipt?",
        "example": "Non merci, c'est très bien comme ça. Bonne journée !",
        "notes": "Close shop exchanges with 'Merci, bonne journée !' (day) or 'Bonne soirée !' (evening).",
        "voice_dialect": "fr-FR",
    },
]


FRENCH_STARTER_DRILLS: list[dict[str, Any]] = [
    {
        "title": "Morning Boulangerie Order",
        "category": "scenario",
        "difficulty": "A2",
        "prompt": (
            "Walk into a neighborhood boulangerie. Open with 'Bonjour', order a traditional baguette, "
            "two croissants, and an espresso to go, ask to pay by card, and wish them a good day."
        ),
        "target_phrase": "Bonjour ! Je voudrais une baguette tradition, deux croissants et un espresso à emporter, s'il vous plaît. Je peux payer par carte ? Merci, bonne journée !",
        "focus_sounds": ["nasal_vowels", "french_u", "polite_openings"],
    },
    {
        "title": "Metro & Train Station Directions",
        "category": "scenario",
        "difficulty": "A2",
        "prompt": (
            "Ask a station attendant which line goes to the city center, how many stops it is, "
            "and buy two round-trip tickets."
        ),
        "target_phrase": "Bonjour, excusez-moi — quelle ligne va vers le centre-ville et combien d'arrêts faut-il ? Je voudrais deux billets aller-retour, s'il vous plaît.",
        "focus_sounds": ["uvular_r", "liaison", "nasal_vowels"],
    },
    {
        "title": "Hotel Early Check-In & Local Recommendation",
        "category": "scenario",
        "difficulty": "A2-B1",
        "prompt": (
            "Arrive at your hotel before check-in. Give your reservation, ask if you can store your "
            "suitcases, and ask for a quiet bistro nearby."
        ),
        "target_phrase": "Bonjour, j'ai une réservation pour trois nuits. Est-ce qu'on pourrait laisser nos valises ici en attendant ? Et auriez-vous un bon bistro à nous conseiller dans le quartier ?",
        "focus_sounds": ["uvular_r", "french_u", "natural_rhythm"],
    },
    {
        "title": "Minimal Pairs: French U vs. OU & Nasal Vowels",
        "category": "minimal_pairs",
        "difficulty": "All Levels",
        "prompt": (
            "Contrast rounded front 'u' vs back 'ou', and crisp nasal vowels without pronouncing a final 'n': "
            "tu / tout · rue / roue · dessous / dessus · bon / bonne."
        ),
        "target_phrase": "Tu, tout. Rue, roue. Dessous, dessus. Bon, bonne.",
        "focus_sounds": ["french_u", "nasal_vowels", "uvular_r"],
    },
]


JAPANESE_STARTER_CARDS: list[dict[str, Any]] = [
    # ── Deck 1: Dining & Cafés ──
    {
        "deck": "Dining & Cafés",
        "card_type": "speak",
        "front": "Order an iced coffee to go politely",
        "back": "アイスコーヒーを一つ、テイクアウトでお願いします。(Aisu kōhī o hitotsu, teikuauto de onegaishimasu.)",
        "example": "すみません、アイスコーヒーを一つ、テイクアウトでお願いします。",
        "notes": "Hold the long vowels in kōhī clearly.",
        "voice_dialect": "ja-JP",
    },
    {
        "deck": "Dining & Cafés",
        "card_type": "speak",
        "front": "Say you are a party of two when entering a restaurant",
        "back": "二人です。(Futari desu.)",
        "example": "こんばんは、二人です。予約していません。",
        "notes": "Hold up two fingers naturally; 'Yoyaku shite imasen' = we don't have a reservation.",
        "voice_dialect": "ja-JP",
    },
    {
        "deck": "Dining & Cafés",
        "card_type": "speak",
        "front": "Ask what the restaurant recommends",
        "back": "おすすめは何ですか？(Osusume wa nan desu ka?)",
        "example": "すみません、今日のおすすめは何ですか？",
        "notes": "Keep 'desu' lightly devoiced at the end ('dess') rather than 'de-soo'.",
        "voice_dialect": "ja-JP",
    },
    {
        "deck": "Dining & Cafés",
        "card_type": "speak",
        "front": "Ask for the check at a restaurant",
        "back": "すみません、お会計お願いします。(Sumimasen, okaikei onegaishimasu.)",
        "example": "ごちそうさまでした！お会計お願いします。",
        "notes": "Clear, even rhythm across every mora; 'Gochisōsama deshita' thanks the kitchen after eating.",
        "voice_dialect": "ja-JP",
    },
    # ── Deck 2: Transit & Directions ──
    {
        "deck": "Transit & Directions",
        "card_type": "speak",
        "front": "Ask someone politely to speak a little more slowly",
        "back": "すみません、もう少しゆっくり話していただけますか？(Sumimasen, mō sukoshi yukkuri hanashite itadakemasu ka?)",
        "example": "すみません、もう一度ゆっくりお願いします。",
        "notes": "Pause clearly on the double consonant 'kk' in 'yukkuri'.",
        "voice_dialect": "ja-JP",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "speak",
        "front": "Ask where the nearest train station or exit is",
        "back": "すみません、駅はどこですか？(Sumimasen, eki wa doko desu ka?)",
        "example": "すみません、東口はどこですか？(Where is the East Exit?)",
        "notes": "Use 'deguchi' (出口) for exit; 'higashiguchi' = east exit.",
        "voice_dialect": "ja-JP",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "recall",
        "front": "Ask whether this train goes to Shinjuku",
        "back": "この電車は新宿に行きますか？(Kono densha wa Shinjuku ni ikimasu ka?)",
        "example": "すみません、この電車は新宿に止まりますか？(Does it stop at Shinjuku?)",
        "notes": "'Tomarimasu ka?' (stops at) is crucial when checking express vs local trains.",
        "voice_dialect": "ja-JP",
    },
    {
        "deck": "Transit & Directions",
        "card_type": "speak",
        "front": "Check in at a hotel and ask to store luggage",
        "back": "チェックインをお願いします。荷物を預けられますか？(Chekkuin o onegaishimasu. Nimotsu o azukeraremasu ka?)",
        "example": "予約している〜です。先に荷物を預けられますか？",
        "notes": "'Nimotsu' = luggage/bags.",
        "voice_dialect": "ja-JP",
    },
    # ── Deck 3: Shops & Everyday ──
    {
        "deck": "Shops & Everyday",
        "card_type": "listen",
        "front": "A convenience store clerk asks: « 袋はご利用ですか？ / 温めますか？ »",
        "back": "Do you need a bag? / Shall I warm this up?",
        "example": "袋は大丈夫です。温めてください。(No bag needed. Please warm it up.)",
        "notes": "'Daijōbu desu' politely means 'No thank you / I'm fine' in shops.",
        "voice_dialect": "ja-JP",
    },
    {
        "deck": "Shops & Everyday",
        "card_type": "speak",
        "front": "Ask how much an item costs and if card / IC payment is OK",
        "back": "これはいくらですか？カードは使えますか？(Kore wa ikura desu ka? Kādo wa tsukaemasu ka?)",
        "example": "すみません、Suicaは使えますか？",
        "notes": "Hold the long 'ā' in 'kādo' (card).",
        "voice_dialect": "ja-JP",
    },
    {
        "deck": "Shops & Everyday",
        "card_type": "cloze",
        "front": "Complete: « すみません、英語のメニューは ___ か？ » (Do you have an English menu?)",
        "back": "あります — « すみません、英語のメニューはありますか？ » (Eigo no menyū wa arimasu ka?)",
        "example": "写真のメニューはありますか？(Do you have a picture menu?)",
        "notes": "'... wa arimasu ka?' is your all-purpose 'Do you have...?' pattern.",
        "voice_dialect": "ja-JP",
    },
    {
        "deck": "Shops & Everyday",
        "card_type": "recall",
        "front": "Excuse me / Thank you very much / Please (everyday polite trio)",
        "back": "すみません (Sumimasen) · ありがとうございます (Arigatō gozaimasu) · お願いします (Onegaishimasu)",
        "example": "すみません、これをお願いします。ありがとうございます！",
        "notes": "Keep every syllable crisp and even, holding long 'ō' in 'arigatō'.",
        "voice_dialect": "ja-JP",
    },
]


JAPANESE_STARTER_DRILLS: list[dict[str, Any]] = [
    {
        "title": "Café & Restaurant Order",
        "category": "scenario",
        "difficulty": "A1-A2",
        "prompt": (
            "Enter a café for two people, ask for a recommendation, order an iced coffee to go, "
            "and politely ask for the check."
        ),
        "target_phrase": "すみません、二人です。おすすめは何ですか？アイスコーヒーを一つ、テイクアウトでお願いします。お会計お願いします。",
        "focus_sounds": ["long_vowels", "devoiced_u", "even_mora_rhythm"],
    },
    {
        "title": "Train Station Platform Check",
        "category": "scenario",
        "difficulty": "A1-A2",
        "prompt": (
            "Ask a station attendant whether the next train stops at Shinjuku, where the East Exit is, "
            "and ask them to repeat a little slower."
        ),
        "target_phrase": "すみません、この電車は新宿に止まりますか？もう少しゆっくりお願いします。東口はどこですか？",
        "focus_sounds": ["double_consonants", "even_mora_rhythm", "long_vowels"],
    },
    {
        "title": "Convenience Store Checkout",
        "category": "scenario",
        "difficulty": "A1",
        "prompt": (
            "Check out at a convenience store: ask if you can pay by card, say you don't need a bag, "
            "ask them to warm up your bento, and say thank you."
        ),
        "target_phrase": "カードは使えますか？袋は大丈夫です。温めてください。ありがとうございます。",
        "focus_sounds": ["long_vowels", "even_mora_rhythm", "polite_endings"],
    },
    {
        "title": "Minimal Pairs: Long Vowels & Double Consonants",
        "category": "minimal_pairs",
        "difficulty": "All Levels",
        "prompt": (
            "Hold long vowels for a full two beats and pause cleanly on double consonants: "
            "obasan / obāsan · biru / bīru · kite / kitte · saka / sakka."
        ),
        "target_phrase": "おばさん、おばあさん。ビル、ビール。きて、きって。さか、さっか。",
        "focus_sounds": ["long_vowels", "double_consonants", "even_mora_rhythm"],
    },
]


BARCELONA_STARTER_CARDS: list[dict[str, Any]] = [
    # ── Deck 1: Ordering & Tapas ──
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Ask for an iced coffee to go at a Barcelona café (local phrasing)",
        "back": "¿Me pones un café con hielo para llevar, por favor?",
        "example": "Bon dia! ¿Me pones un café con hielo para llevar, por favor?",
        "notes": "In Spain, '¿Me pones...?' is the friendly, everyday way to order (instead of '¿Me das...?'). 'Un café con hielo' comes as espresso + a glass of ice.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Order a draft beer and patatas bravas to share",
        "back": "Una caña y unas patatas bravas para compartir, por favor.",
        "example": "Para empezar, una caña y unas patatas bravas para compartir.",
        "notes": "A 'caña' is a small cold draft beer (~200ml) — the default order at tapas bars. Notice 'patatas' (Spain) vs 'papas' (Latin America).",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Ask the server what tapas they recommend today",
        "back": "¿Qué nos recomiendas de tapas hoy?",
        "example": "Es nuestra primera vez aquí — ¿qué nos recomiendas de tapas hoy?",
        "notes": "Using 'tú' ('recomiendas') with waiters in casual Barcelona bars is completely normal and friendly.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Ask for a table for two on the patio",
        "back": "¿Tienen mesa para dos en la terraza?",
        "example": "Buenas tardes, ¿tienen mesa para dos en la terraza?",
        "notes": "Using '¿Tienen...?' (Latin American ustedes) is 100% natural and understood in Barcelona; locals say '¿Tenéis...?'.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "recall",
        "front": "Ask for the check politely in Spain",
        "back": "Cuando puedas, ¿nos traes la cuenta, por favor?",
        "example": "Disculpa, cuando puedas, ¿nos traes la cuenta?",
        "notes": "'Cuando puedas' softens the request nicely in busy restaurants. In Catalan menus/bars you'll also see 'El compte'.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "cloze",
        "front": "Complete: «¿Este plato ___ marisco o frutos secos?» (Does this dish contain shellfish or nuts?)",
        "back": "lleva — «¿Este plato lleva marisco o frutos secos?»",
        "example": "Perdona, ¿la salsa lleva frutos secos?",
        "notes": "In Spain, 'llevar' is the standard verb for ingredients in a dish ('¿Qué lleva?' = What's in it?).",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "speak",
        "front": "Say everything was delicious and ask if you can pay by card",
        "back": "Todo estaba buenísimo. ¿Se puede pagar con tarjeta?",
        "example": "Todo estaba buenísimo, gracias. ¿Se puede pagar con tarjeta?",
        "notes": "Watch the crisp Spanish vowels in 'buenísimo' (bwe-NEE-see-mo) — avoid letting final '-o' glide into English 'oh-w'.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "recall",
        "front": "Ask for tap water vs. sparkling water",
        "back": "Agua del grifo / Agua con gas",
        "example": "¿Me puedes traer una jarra de agua del grifo, por favor?",
        "notes": "Spanish restaurants are legally required to offer free tap water ('agua del grifo'). In Catalan: 'aigua amb gas / sense gas'.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Ordering & Tapas",
        "card_type": "recall",
        "front": "What does 'el menú del día' mean at lunch?",
        "back": "Fixed-price weekday lunch (starter, main, drink, bread, dessert/coffee)",
        "example": "¿Todavía tienen menú del día?",
        "notes": "Usually served ~13:30–16:00 and one of the best food deals in Barcelona.",
        "voice_dialect": "es-ES",
    },
    # ── Deck 2: Transit & Everyday ──
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Ask someone politely to repeat a bit more slowly",
        "back": "Perdona, ¿me lo puedes repetir un poco más despacio?",
        "example": "Perdona, estoy practicando español — ¿me lo puedes repetir más despacio?",
        "notes": "Your #1 anti-freeze lifeline! Notice single-tap 'r' in 'perdona' and 'repetir' (initial 'r' in 'repetir' is rolled).",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Check in at a hotel with a reservation under your name",
        "back": "Hola, tenemos una reserva para hoy a nombre de...",
        "example": "Buenas tardes, tenemos una reserva para tres noches a nombre de García.",
        "notes": "Clean, crisp delivery: 're-SER-va' (stress on second syllable, single-tap r on the second r).",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Ask which metro exit leads toward Passeig de Gràcia",
        "back": "Disculpa, ¿cuál es la salida hacia Passeig de Gràcia?",
        "example": "Perdona, ¿sabes cuál es la salida hacia Passeig de Gràcia?",
        "notes": "On metro signs, 'Salida' appears in Catalan as 'Sortida'.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "recall",
        "front": "Ask where to buy a 10-ride T-Casual metro pass",
        "back": "¿Dónde puedo comprar una tarjeta T-Casual?",
        "example": "¿La T-Casual sirve también para el autobús y el tren al aeropuerto?",
        "notes": "T-Casual covers 10 metro/bus rides in Zone 1 (note: T-Casual works on the R2 Nord airport train, not the L9 Sud airport metro).",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "cloze",
        "front": "Complete: «¿Cuánto ___ el tren desde Sants hasta Girona?» (How long does the train take?)",
        "back": "tarda — «¿Cuánto tarda el tren desde Sants hasta Girona?»",
        "example": "¿Cuánto tarda en llegar el próximo tren?",
        "notes": "'Tardar' is the everyday verb for how long something takes.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Ask if you can leave your luggage before check-in",
        "back": "¿Podríamos dejar las maletas aquí hasta la hora del check-in?",
        "example": "Llegamos un poco temprano — ¿podríamos dejar las maletas aquí?",
        "notes": "Conditional '¿Podríamos...?' sounds warm and polite everywhere in the Spanish-speaking world.",
        "voice_dialect": "es-MX",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "recall",
        "front": "Ask what time a shop or museum closes",
        "back": "¿A qué hora cierran hoy?",
        "example": "Perdona, ¿a qué hora cierran la tienda hoy?",
        "notes": "Remember many small Barcelona shops close for midday break (~14:00–17:00) and stay open later in the evening.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Transit & Everyday",
        "card_type": "speak",
        "front": "Politely fix a wrong item in your order",
        "back": "Perdona, creo que pedimos el agua sin gas, no con gas.",
        "example": "Disculpa, creo que hubo un pequeño error — pedimos las bravas sin picante.",
        "notes": "'Creo que pedimos...' keeps the tone friendly and non-confrontational.",
        "voice_dialect": "es-MX",
    },
    # ── Deck 3: Spain Ear & Vocab Swaps (Latin America -> Spain) ──
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Spain waiter asks: «¿Qué vais a tomar?» (vosotros listening)",
        "back": "What are you all going to have? (Latin American equiv: ¿Qué van a tomar?)",
        "example": "Buenas, ¿qué vais a tomar de beber?",
        "notes": "You don't have to conjugate vosotros yourself — just recognize '-áis / -éis / -ís' as 'you all' when locals talk to your group!",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Spain host asks: «¿Habéis reservado?»",
        "back": "Have you all made a reservation? (Latin American equiv: ¿Hicieron reservación?)",
        "example": "Hola, buenas noches, ¿habéis reservado?",
        "notes": "Spain uses present perfect ('habéis reservado', 'hemos llegado') for recent/same-day past actions where Latin America often uses preterite.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "recall",
        "front": "Latin America 'jugo de naranja' → Spain equivalent?",
        "back": "zumo de naranja",
        "example": "Un zumo de naranja natural, por favor.",
        "notes": "Hear the Castilian 'z' (/θ/) on 'zumo' — totally fine if you pronounce it with /s/ or say 'zumo'.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "recall",
        "front": "Mexico 'mesero / boleto / carro / papas' → Spain equivalents?",
        "back": "camarero · billete · coche · patatas",
        "example": "El camarero trajo las patatas; compramos el billete de tren.",
        "notes": "These four swaps come up constantly on signs, menus, and audio announcements in Spain.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Local gives directions: «Coges la línea 3 hasta Diagonal y luego bajas.»",
        "back": "Take Line 3 to Diagonal and then get off. (In Spain, 'coger' simply means 'to take/catch'!)",
        "example": "Puedes coger el metro o un taxi desde aquí.",
        "notes": "Classic regional double-take! In Spain 'coger' is 100% neutral everyday speech for taking transit, picking up objects, or answering the phone.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Spain cashier says: «Vale, perfecto — venga, ¡hasta luego!»",
        "back": "Okay, great — alright then, see you later!",
        "notes": "'Vale' (= okay/got it, Mexican 'órale/está bien') and 'venga' (= alright/let's go/bye) are the two highest-frequency words you'll hear in Spain.",
        "example": "—¿Con tarjeta? —Sí, por favor. —Vale, acerca aquí.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "recall",
        "front": "Restaurant signs say 'Aseos' or 'Servicios' — what are they?",
        "back": "Restrooms / bathrooms (Latin America: baños)",
        "example": "Perdona, ¿dónde están los aseos?",
        "notes": "You'll see 'Aseos' or 'Servicios' (or Catalan 'Lavabos') on almost every café and restaurant sign.",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "listen",
        "front": "Shop clerk asks: «¿Queréis bolsa o así está bien?»",
        "back": "Do you all want a bag, or is it fine like this?",
        "example": "—¿Queréis bolsa? —No, así está bien, gracias.",
        "notes": "Super common at bakeries, supermarkets, and shops (bags cost a few cents in Spain).",
        "voice_dialect": "es-ES",
    },
    {
        "deck": "Spain Ear & Vocab Swaps",
        "card_type": "recall",
        "front": "Mexico 'hacer fila / lentes / celular' → Spain equivalents?",
        "back": "hacer cola · gafas · móvil",
        "example": "Hay que hacer cola aquí; me dejé las gafas y el móvil.",
        "notes": "Useful for museum lines ('la cola'), sunglasses ('gafas de sol'), and phone/SIM shops ('móvil').",
        "voice_dialect": "es-ES",
    },
    # ── Deck 4: Catalan Signs & Greetings (Barcelona Survival) ──
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "speak",
        "front": "Warm Barcelona morning greeting (Catalan)",
        "back": "Bon dia!",
        "example": "Bon dia! ¿Me pones un cortado, por favor?",
        "notes": "Opening with 'Bon dia!' (morning) or 'Bona tarda!' (afternoon) before switching to Spanish always earns smiles in Barcelona.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "speak",
        "front": "Thank you very much & Please (Catalan)",
        "back": "Moltes gràcies · Si us plau",
        "example": "Moltes gràcies, adéu!",
        "notes": "'Si us plau' sounds roughly like 'syoos plow'; 'Moltes gràcies' like 'MOHL-tuhs GRAH-syuhs'.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: SORTIDA",
        "back": "Exit (Spanish: Salida)",
        "example": "Sortida → Passeig de Gràcia",
        "notes": "Every metro station, museum, and train platform in Barcelona marks exits with 'Sortida'.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: OBERT / TANCAT",
        "back": "Open / Closed (Spanish: Abierto / Cerrado)",
        "example": "Sign on a bakery door: Obert de 8h a 20h",
        "notes": "Saves you from pushing locked shop doors during afternoon break!",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: FORN DE PA · MERCAT",
        "back": "Bakery (bread oven) · Market",
        "example": "Forn de pa artesanal — Mercat de Santa Caterina",
        "notes": "Look for 'Forn de pa' on neighborhood corners for fresh croissants, ensaïmadas, and sandwiches.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "MENU: PA AMB TOMÀQUET",
        "back": "Toasted bread rubbed with ripe tomato, olive oil, and salt",
        "example": "Una ració de pa amb tomàquet i pernil ibèric.",
        "notes": "The iconic Catalan staple — appears on practically every Barcelona menu ('pernil' = ham/jamón).",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: CARRER (C/) · PLAÇA (Pl.) · RAMBLA",
        "back": "Street · Plaza/Square · Wide tree-lined promenade",
        "example": "Carrer de Verdi, Plaça del Sol (Gràcia)",
        "notes": "Street maps and addresses in Barcelona use 'C/' for Carrer and 'Pl.' for Plaça.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "sign",
        "front": "SIGN: EMPÈNYER / ESTIRAR",
        "back": "Push / Pull (on doors)",
        "example": "Café glass door: Empènyer / Estirar",
        "notes": "One of the funniest daily micro-wins when walking around Barcelona.",
        "voice_dialect": "ca",
    },
    {
        "deck": "Catalan Signs & Greetings",
        "card_type": "speak",
        "front": "Excuse me & Goodbye (Catalan)",
        "back": "Perdó · Adéu!",
        "example": "Perdó! ... Moltes gràcies, adéu!",
        "notes": "'Adéu' (ah-DEH-oo) is universal when leaving shops, cafés, and elevators.",
        "voice_dialect": "ca",
    },
]


BARCELONA_STARTER_DRILLS: list[dict[str, Any]] = [
    {
        "title": "Bakery in Gràcia (Morning Order)",
        "category": "scenario",
        "difficulty": "A2",
        "prompt": (
            "You walk into a neighborhood 'forn de pa' in Gràcia at 9am. Open with a quick Catalan "
            "greeting ('Bon dia'), then ask in Spanish what's fresh out of the oven, order two pastries "
            "and an iced coffee to go, and say thanks."
        ),
        "target_phrase": "Bon dia! ¿Qué tienen recién hecho hoy? ¿Me pones dos croissants y un café con hielo para llevar, por favor? Moltes gràcies.",
        "focus_sounds": ["pure_vowels", "single_tap_r", "catalan_greeting"],
    },
    {
        "title": "Busy Tapas Bar in El Born",
        "category": "scenario",
        "difficulty": "A2-B1",
        "prompt": (
            "You arrive at a lively tapas bar without a reservation. Ask for a table for two on the "
            "terrace, ask what the server recommends, order two tapas to share plus a caña, and ask "
            "whether one dish contains shellfish."
        ),
        "target_phrase": "Buenas noches, ¿tienen mesa para dos en la terraza? ¿Qué nos recomiendas? Vamos a pedir unas bravas y pan con tomate para compartir, y una caña. Perdona, ¿este plato lleva marisco?",
        "focus_sounds": ["single_tap_r", "word_stress", "natural_spain_ordering"],
    },
    {
        "title": "Barcelona Sants Train Station",
        "category": "scenario",
        "difficulty": "A2-B1",
        "prompt": (
            "You're planning a day trip to Girona from Barcelona Sants. Ask the ticket desk what time "
            "the next fast train leaves, how long it takes, and buy two round-trip tickets."
        ),
        "target_phrase": "Hola, ¿a qué hora sale el próximo tren rápido a Girona y cuánto tarda? Queremos dos billetes de ida y vuelta, por favor.",
        "focus_sounds": ["rolled_rr", "pure_vowels", "spain_vocab"],
    },
    {
        "title": "Hotel Early Arrival",
        "category": "scenario",
        "difficulty": "A2",
        "prompt": (
            "You arrive at your hotel at 11am before check-in. Say you have a reservation for four "
            "nights, ask if you can store your suitcases, and ask for a local lunch recommendation nearby."
        ),
        "target_phrase": "Hola, tenemos una reserva para cuatro noches. Llegamos un poco temprano — ¿podríamos dejar las maletas aquí? Y por cierto, ¿nos recomiendan un buen sitio para comer por aquí cerca?",
        "focus_sounds": ["single_tap_r", "conditional_polite", "pure_vowels"],
    },
    {
        "title": "Minimal Pairs: Single-Tap R vs. Rolled RR & Vowels",
        "category": "minimal_pairs",
        "difficulty": "All Levels",
        "prompt": (
            "Read these pairs cleanly with crisp Spanish vowels (no English '-ow/-ey' glide) and a clear "
            "contrast between tapped 'r' and rolled 'rr': pero / perro · caro / carro · para / parra · hablo / habló."
        ),
        "target_phrase": "Pero, perro. Caro, carro. Para, parra. Hablo, habló.",
        "focus_sounds": ["single_tap_r", "rolled_rr", "word_stress", "pure_vowels"],
    },
    {
        "title": "Recovery & Small Talk (Zero-Freeze Drill)",
        "category": "scenario",
        "difficulty": "B1",
        "prompt": (
            "A local speaks rapidly in Spain Spanish and you only catch half of it. Politely ask them to "
            "repeat more slowly, explain you're visiting and practicing your Spanish, "
            "and ask how long they've lived in Barcelona."
        ),
        "target_phrase": "Perdona, ¿me lo puedes repetir un poco más despacio? Estamos de visita y estoy practicando mi español. ¿Cuánto tiempo llevas viviendo en Barcelona?",
        "focus_sounds": ["natural_rhythm", "pure_vowels", "spain_idioms"],
    },
]


PLACEMENT_ITEMS: dict[str, list[dict[str, Any]]] = {
    "es": [
        {
            "id": "p1",
            "kind": "write",
            "level": "A1-A2",
            "prompt": "Write how you would say in Spanish: 'Hi, a table for two please — and an iced coffee to go.'",
            "target": "Hola, una mesa para dos por favor, y un café con hielo para llevar.",
        },
        {
            "id": "p2",
            "kind": "write",
            "level": "A2",
            "prompt": "Write how you would say in Spanish: 'Yesterday we walked around the neighborhood and had really good food.'",
            "target": "Ayer caminamos por el barrio y comimos riquísimo.",
        },
        {
            "id": "p3",
            "kind": "write",
            "level": "B1",
            "prompt": "Write how you would say in Spanish: 'Sorry, could you repeat that a little slower? We're looking for the metro exit.'",
            "target": "Disculpa, ¿me lo podrías repetir un poco más despacio? Estamos buscando la salida del metro.",
        },
        {
            "id": "p4",
            "kind": "translate",
            "level": "A2-B1",
            "prompt": "A host at a café says: «Buenas, ¿tienen reservación o prefieren sentarse en la barra? ¿Qué les traigo de tomar?» — What did they just ask you?",
            "expected": "Whether you have a reservation or prefer to sit at the bar, and what they can bring you to drink.",
        },
        {
            "id": "p5",
            "kind": "translate",
            "level": "B1",
            "prompt": "Translate naturally into Spanish: 'We got here a little early — could we leave our bags here until check-in?'",
            "expected": "Llegamos un poco temprano — ¿podríamos dejar las maletas aquí hasta el check-in?",
        },
    ],
    "default": [
        {
            "id": "p1",
            "kind": "translate",
            "level": "A1-A2",
            "prompt": "Introduce yourself briefly in your target language and say where you're visiting from.",
            "expected": "Basic greeting + origin.",
        },
        {
            "id": "p2",
            "kind": "translate",
            "level": "A2",
            "prompt": "Order a coffee and ask for the check politely in your target language.",
            "expected": "Polite café order + bill request.",
        },
        {
            "id": "p3",
            "kind": "translate",
            "level": "B1",
            "prompt": "Ask someone politely to repeat more slowly because you're still practicing.",
            "expected": "Polite clarification phrase.",
        },
    ],
}


def get_starter_cards(preset_key: str) -> list[dict[str, Any]]:
    if preset_key in {"spanish_travel", "spanish_general"}:
        return [dict(c) for c in SPANISH_TRAVEL_STARTER_CARDS]
    if preset_key == "barcelona_from_mx":
        return [dict(c) for c in BARCELONA_STARTER_CARDS]
    if preset_key == "french_travel":
        return [dict(c) for c in FRENCH_STARTER_CARDS]
    if preset_key == "japanese_travel":
        return [dict(c) for c in JAPANESE_STARTER_CARDS]
    return []


def get_starter_drills(preset_key: str) -> list[dict[str, Any]]:
    if preset_key in {"spanish_travel", "spanish_general"}:
        return [dict(d) for d in SPANISH_TRAVEL_STARTER_DRILLS]
    if preset_key == "barcelona_from_mx":
        return [dict(d) for d in BARCELONA_STARTER_DRILLS]
    if preset_key == "french_travel":
        return [dict(d) for d in FRENCH_STARTER_DRILLS]
    if preset_key == "japanese_travel":
        return [dict(d) for d in JAPANESE_STARTER_DRILLS]
    return [
        {
            "title": "First Café Order",
            "category": "scenario",
            "difficulty": "A2",
            "prompt": "Greet the barista warmly, order a drink and a snack to go, and say thank you.",
            "target_phrase": "",
            "focus_sounds": ["clarity", "natural_rhythm"],
        }
    ]


_PLACEMENT_PUBLIC_KEYS: tuple[str, ...] = ("id", "kind", "level", "prompt")


def get_placement_items(target_lang: str) -> list[dict[str, Any]]:
    code = (target_lang or "es").strip().lower()[:2]
    raw = PLACEMENT_ITEMS.get(code, PLACEMENT_ITEMS["default"])
    return [{k: item[k] for k in _PLACEMENT_PUBLIC_KEYS if k in item} for item in raw]
