from __future__ import annotations

from typing import Any

from toolbox_core.sandbox import StreamingProposalSanitizer as _CoreStreamingProposalSanitizer


class StreamingProposalSanitizer(_CoreStreamingProposalSanitizer):
    """Strips ```<fence_tag> ... ``` blocks and partial opening fences from live SSE streams."""

    def __init__(self, fence_tag: str = "health-proposal") -> None:
        super().__init__(fence_tag)


def build_omni_parse_prompt(
    *,
    text: str,
    default_date: str,
    default_occurred_at: str,
    timezone: str,
    units: str,
    active_meds: list[dict[str, Any]],
    has_image: bool,
    image_filename: str = "",
    has_lab_text: bool = False,
    lab_text: str = "",
    pdf_filename: str = "",
) -> str:
    meds_list = ", ".join(f"{m['name']} ({m.get('dose', '')})".strip() for m in active_meds[:20]) or "None saved"
    media_instructions = ""
    if has_image and image_filename:
        media_instructions = (
            f"\n## Attached Image / Screenshot\n"
            f"An image is saved at `/workspace/{image_filename}`. Use your file-reading tool to inspect it carefully!\n"
            f"- If it is a workout screenshot (Apple Fitness, Peloton, Strava, Garmin, etc.), extract an `activity` entry with title, duration_min, distance_mi, active_kcal, avg_hr, intensity, and date/time if visible.\n"
            f"- If it is a sleep tracker screenshot (Apple Sleep, Oura, Whoop, Fitbit, Garmin), extract a `sleep` vital with sleep_hours, sleep_quality (1-5), bedtime, wake_time, awakenings, hrv_ms, resting_hr.\n"
            f"- If it is a blood pressure cuff / app screenshot, extract a `bp` vital with systolic, diastolic, pulse, and time_of_day.\n"
            f"- If it is a smart scale screenshot, extract a `weight` vital with weight_lb (convert kg to lb if needed) and body_fat_pct.\n"
            f"- If it is a meal photo or nutrition label, extract a `meal` entry with descriptive title, qualitative tags, and reasonable ballpark metrics.\n"
            f"- If it is a bloodwork / lab report screenshot, extract every biomarker into `labs` following the Lab Report Extraction Rules below.\n"
        )
    if pdf_filename:
        media_instructions += (
            f"\n## Attached Scanned Lab PDF\n"
            f"A PDF with no embedded text layer is saved at `/workspace/{pdf_filename}`. "
            f"Use your file-reading tool to inspect every page visually and extract every reported lab test/biomarker into `labs` following the Lab Report Extraction Rules below.\n"
        )
    if has_lab_text or lab_text:
        if lab_text and len(lab_text) <= 18000:
            media_instructions += (
                "\n## Attached Scrubbed Lab PDF Text\n"
                "Extract EVERY reported lab test/biomarker from the scrubbed lab report text below into `labs` (also saved at `/workspace/lab_text.txt`):\n"
                "<<<LAB_TEXT\n"
                f"{lab_text}\n"
                "LAB_TEXT>>>\n"
            )
        else:
            media_instructions += (
                "\n## Attached Scrubbed Lab PDF Text\n"
                "Read `/workspace/lab_text.txt` completely and extract EVERY reported lab test/biomarker into `labs` following the Lab Report Extraction Rules below.\n"
            )

    is_lab_doc = bool(has_lab_text or lab_text or pdf_filename)
    if is_lab_doc:
        output_example = """```json
{
  "entries": [],
  "vitals": [],
  "med_events": [],
  "labs": [
    {
      "test_date": "2025-10-14",
      "panel_name": "Comprehensive Metabolic Panel",
      "biomarker": "Glucose",
      "value_num": 108,
      "value_text": "108",
      "unit": "mg/dL",
      "ref_low": 70,
      "ref_high": 99,
      "flag": "high",
      "notes": "Patient not fasting"
    },
    {
      "test_date": "2025-10-14",
      "panel_name": "Hepatic Function Panel",
      "biomarker": "Direct Bilirubin",
      "value_num": null,
      "value_text": "<0.2",
      "unit": "mg/dL",
      "ref_low": 0.0,
      "ref_high": 0.3,
      "flag": "normal",
      "notes": ""
    },
    {
      "test_date": "2025-10-14",
      "panel_name": "Diagnostic Assay",
      "biomarker": "Rapid Antigen Test",
      "value_num": null,
      "value_text": "Neg",
      "unit": "",
      "ref_low": null,
      "ref_high": null,
      "flag": "normal",
      "notes": ""
    }
  ],
  "summary": "Extracted 3 lab results from Comprehensive Metabolic Panel (2025-10-14)"
}
```"""
    else:
        output_example = f"""```json
{{
  "entries": [
    {{
      "entry_type": "meal",
      "local_date": "{default_date}",
      "occurred_at": "{default_occurred_at}",
      "title": "French dip sandwich",
      "meal_slot": "lunch",
      "tags": ["beef", "refined_carbs", "high_sodium"],
      "metrics": {{"kcal": 750, "protein_g": 42, "fiber_g": 3, "sodium_mg": 1500}},
      "confidence": "medium",
      "needs_review": false,
      "notes": ""
    }}
  ],
  "vitals": [
    {{
      "vital_type": "bp",
      "local_date": "{default_date}",
      "recorded_at": "{default_occurred_at}",
      "time_of_day": "am",
      "systolic": 128,
      "diastolic": 82,
      "pulse": 68,
      "notes": ""
    }}
  ],
  "med_events": [],
  "labs": [],
  "summary": "Short 1-line summary of what was extracted"
}}
```"""

    return f"""You are a fast, pragmatic personal health log parser. Convert the user's quick-log text and/or attached file into clean structured JSON.

## Context
- Current local date (upload/log date): `{default_date}`
- Current local timestamp: `{default_occurred_at}` (timezone: `{timezone}`, preferred units: `{units}`)
- User's active meds/supplements: {meds_list}

## User Input Text
{text or "(No text — extract entirely from the attached image/file.)"}
{media_instructions}
## Parsing Rules
1. Split compound inputs into separate typed items (e.g., `"French dip sandwich, afternoon latte, half hour walk, BP 128/82"` -> 1 `meal` entry, 1 `caffeine` entry, 1 `activity` entry, and 1 `bp` vital).
2. For **meals** (`entry_type: "meal"`): provide a clean readable `title`, `meal_slot` (`breakfast` | `lunch` | `dinner` | `snack`), 2-5 qualitative `tags` (lowercase snake_case like `beef`, `high_protein`, `refined_carbs`, `high_sodium`, `vegetables`, `whole_foods`, `restaurant`, `sweet`, `dairy`), and **rough realistic ballpark** `metrics`: `kcal`, `protein_g`, `fiber_g`, `sodium_mg`, `sugar_g`. Never refuse or ask clarifying questions — estimate sensibly and set `confidence` (`high` | `medium` | `low`).
3. For **caffeine** (`entry_type: "caffeine"`): estimate `caffeine_mg` (e.g., coffee ~120, espresso/latte ~100, tea ~50) and preserve accurate `occurred_at` time (critical for sleep correlations!). If it's a sugary/milky coffee drink like a latte, you may also include `kcal`.
4. For **alcohol** (`entry_type: "alcohol"`): estimate `std_drinks` (e.g., 1 regular beer/wine = 1.0, 1 craft IPA = 1.2) and `kcal`.
5. For **activities** (`entry_type: "activity"`): extract `duration_min`, `intensity` (`light` | `moderate` | `vigorous`), and optional `distance_mi`, `active_kcal`, `avg_hr`.
6. For **symptoms** (`entry_type: "symptom"`): extract `severity_1_5` (1-5) and concise tags (e.g. `headache`, `reflux`, `woke_at_3am`, `soreness`).
7. For **vitals** (`vitals` array): `vital_type` must be one of `weight`, `bp`, `sleep`, `checkin`. Put all numeric fields directly as top-level keys on each vital object (NEVER nested inside `metrics`), along with `local_date` (`YYYY-MM-DD`), `recorded_at` (`YYYY-MM-DDTHH:MM`), `time_of_day` (`am` | `pm`), and optional `notes`:
   - `weight`: `weight_lb` (always convert kg to lb via `kg * 2.20462`), optional `body_fat_pct`
   - `bp`: `systolic` (integer mmHg), `diastolic` (integer mmHg), optional `pulse` (integer bpm)
   - `sleep`: `sleep_hours` (float), optional `sleep_quality` (1-5), `bedtime` (`HH:MM`), `wake_time` (`HH:MM`), `awakenings` (int), `hrv_ms` (float), `resting_hr` (int)
   - `checkin`: optional `energy` (1-5), `mood` (1-5), `stress` (1-5)
8. For **medications** mentioned as taken/skipped (e.g. `"took 400mg ibuprofen"` or `"took morning meds"`), output in `med_events`.
9. For **bloodwork / lab reports** (`labs` array) — **Lab Report Extraction Rules**:
   - Extract EVERY reported test or biomarker into `labs` (including single-test reports like TSH and qualitative/non-blood lab tests like Rapid Antigen Test). Do NOT put lab results into `entries` or `vitals`.
   - Use ONLY these exact keys on every object in `labs`: `test_date`, `panel_name`, `biomarker`, `value_num`, `value_text`, `unit`, `ref_low`, `ref_high`, `flag`, `notes`.
   - `test_date`: MUST be the specimen **Collection date** (`Collected on ...` / `Collection date: ...` / `Date Collected`) formatted as `YYYY-MM-DD` (fall back to Result date only if no Collection date is present; fall back to `{default_date}` ONLY if no lab date appears anywhere in the report). NEVER use the browser/portal print date in the page header/footer (e.g. `01/15/26, 2:10 PM`), clinician message date, or DOB!
   - `panel_name`: Clean Title Case name of the panel/order from the report header (e.g., `"Basic Metabolic Panel"`, `"Hepatic Function Panel"`, `"Thyroid Panel"`, `"Diagnostic Assay"`).
   - `biomarker`: Exact reported test/biomarker name (e.g., `"Sodium"`, `"CO2 (Bicarbonate)"`, `"ALT"`, `"TSH"`, `"Rapid Antigen Test"`).
   - `value_num` and `value_text`: For numeric values (e.g., `140`, `4.2`, `0.95`, `8.1`, `92`), set BOTH `value_num` (JSON number) AND `value_text` (string like `"140"`, `"0.95"`). For inequality or qualitative results (e.g., `"<0.2"`, `">60"`, `"Neg"`, `"Positive"`), set `value_num: null` and keep the exact result in `value_text` (`"<0.2"`, `"Neg"`). NEVER leave both empty!
   - `unit`: Exact measurement unit (e.g., `"mmol/L"`, `"mg/dL"`, `"U/L"`, `"g/dL"`, `"mL/min/1.73 m2"`, or `""` for qualitative tests). Do not repeat the unit inside `value_text`.
   - `ref_low` and `ref_high`: Numeric bounds from the stated Normal range (e.g., `Normal range: 136 - 145 mmol/L` -> `ref_low: 136, ref_high: 145`; `Normal value: <1.1 mg/dL` -> `ref_low: null, ref_high: 1.1`; `Normal value: >60` -> `ref_low: 60, ref_high: null`; qualitative `Normal value: Neg` -> `ref_low: null, ref_high: null`). Note: patient-portal PDFs sometimes repeat range-bar tick numbers doubled on one line (e.g., `136136 145145` right before `140`); ignore those doubled axis ticks and read the actual `Normal range:` and the actual result value!
   - `flag`: Must be one of `"normal"`, `"high"`, `"low"`, `"borderline"`, `"abnormal"`.
   - `notes`: Brief clinical context from the report when relevant (e.g., `"Patient not fasting; reference range applies only to fasting state."`, `"CKD-EPI Creatinine 2021 equation"`, `"Specimen: Throat swab"`).
10. For non-lab `entries`/`vitals`, infer `local_date` and `occurred_at` (`YYYY-MM-DDTHH:MM`) from hints like `"yesterday"`, `"for lunch"` (~12:30), `"this morning"` (~08:00), or timestamps visible on a screenshot. Default to `{default_date}` and `{default_occurred_at}`.
11. Set `needs_review: true` ONLY if a screenshot was blurry/ambiguous or an entry was genuinely unclear.

## Required Output Format
Return ONLY a single fenced JSON object (no extra prose outside the fence):
{output_example}
"""


def build_advisor_prompt(
    *,
    user_message: str,
    profile: dict[str, Any],
    dashboard: dict[str, Any],
    is_followup: bool = False,
    custom_prompt: str = "",
    extra_context: str = "",
) -> str:
    kpis = dashboard.get("kpis") or {}
    playbook = [i for i in (dashboard.get("interventions") or []) if i["status"] == "playbook"]
    testing = [i for i in (dashboard.get("interventions") or []) if i["status"] == "testing"]
    ideas = [i for i in (dashboard.get("interventions") or []) if i["status"] == "idea"]
    archived = [i for i in (dashboard.get("interventions") or []) if i["status"] in {"archived", "paused"}]
    protocols = dashboard.get("protocols") or []
    regressions = dashboard.get("regression_alerts") or []
    corrs = dashboard.get("correlations") or []

    playbook_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** (7d: {i['adherence_7d_done']}/{i['adherence_7d_total']}, streak {i['streak_days']}d; proven: {i.get('proven_effect_summary') or 'active'})"
        for i in playbook
    ) or "- None yet."

    testing_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** (since {i['start_date']}, target {i['metric_label']}{' +1d lag' if i.get('outcome_lag_days') else ''}: baseline={i['baseline_avg']} vs during={i['during_avg']}, delta={i['delta']} {i['metric_unit']}, 7d={i['adherence_7d_done']}/{i['adherence_7d_total']})"
        for i in testing
    ) or "- None currently testing."

    ideas_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** (target {i['metric_label']}; rule: {i.get('rule_text') or 'saved idea'})"
        for i in ideas
    ) or "- None queued yet."

    protocols_lines = "\n".join(
        f"- [{p['id']}] **{p['title']}**"
        + (f" — _When to use:_ {p['when_to_use']}" if p.get("when_to_use") else "")
        + (f" [{', '.join(p['tags'])}]" if p.get("tags") else "")
        for p in protocols[:20]
    ) or "- None saved yet."

    archived_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** ({i['status']}): {i.get('outcome_notes') or i.get('proven_effect_summary') or 'stopped'}"
        for i in archived
    ) or "- None."

    reg_lines = "\n".join(f"- {r['title']}: {r['message']}" for r in regressions) or "- None."
    corr_lines = "\n".join(f"- {c['summary']}" for c in corrs[:6]) or "- Not enough days logged yet for guarded correlations."

    header = "" if is_followup else """You are the user's private, evidence-based **AI Health Advisor**. You have Python access to their exact personal health data exported into `/workspace`:
- `/workspace/health_daily.csv` (daily aggregated vitals, sleep, BP AM/PM, weight & 7d MA, kcal/protein/fiber/sodium/caffeine/alcohol, active/walk minutes, energy/mood/stress)
- `/workspace/health_entries.csv` (individual meals, activities, caffeine, alcohol, symptoms with timestamps & tags)
- `/workspace/vitals.csv` (raw weight, BP, sleep, subjective check-in records)
- `/workspace/interventions.json` (Playbook habits, running experiments, saved experiment ideas, archived trials, and daily check-ins)
- `/workspace/protocols.json` (user's saved situational Protocols & Reference Guides in Markdown)
- `/workspace/meds_and_labs.json` (active & historical medications/supplements and bloodwork lab results)
- `/workspace/profile.json` (goals, targets, Health Notes, and queued doctor questions)

## Clinical & Analytical Guardrails
1. **Use real data:** When asked about sleep, weight, BP, or correlations, run a quick Python script over `/workspace/health_daily.csv` and `/workspace/health_entries.csv` to compute actual averages, lag effects, and before/after splits. Cite sample sizes (`n=...`) and distinguish solid patterns from noisy small-sample hints.
2. **Lifestyle-first & safe medical framing:** Focus recommendations on evidence-based diet, sleep, exercise, timing, and habit interventions. **Never** tell the user to stop or change a prescription medication dose on their own — instead frame medication/lab observations as concrete **"questions to bring to your doctor"** (and offer an `add_doctor_question` proposal). If you see BP readings `≥180/120`, highlight them clearly as warranting prompt clinical evaluation.
3. **Respect the Intervention Playbook & Backlog:**
   - Celebrate and protect what's already in **Active Playbook ("What Works")**.
   - Call out any **Regression / Drift Alerts** gently and constructively.
   - **Never re-suggest** an intervention already listed in **Tried & Archived** unless the user explicitly asks to re-test it!
   - Check **Saved Experiment Ideas (Up Next)** so you avoid duplicating queued ideas and can suggest promoting a queued idea when ready.
   - When proposing a primary new experiment (or graduating a winning one), emit a 1-click `start_experiment` / `graduate_intervention` proposal block.
   - When offering **secondary experiment ideas** the user shouldn't activate all at once, proactively emit `save_experiment_idea` proposal card(s) so they can queue them in `Ideas / Up Next` without cluttering Today's checklist.
   - When giving **multi-step situational advice** (such as a 2:30 AM CBT-I wake-up protocol, travel/illness recovery checklist, or pre-bed wind-down guide), proactively emit a `save_protocol` proposal card so the user can save it cleanly to `Protocols & Guides` in 1 click!

## 1-Click Proposal Format
Whenever you recommend creating an experiment, saving a backlog idea, saving a situational protocol/guide, graduating a winning experiment to the Playbook, updating Health Notes, or adding a Doctor Question, include a fenced `health-proposal` JSON block at the end of your reply:
```health-proposal
{
  "action": "start_experiment",
  "title": "Start 14-day experiment: Finish dinner before 7:30 PM",
  "summary": "Test whether earlier dinners improve sleep duration and reduce awakenings.",
  "payload": {
    "title": "Finish dinner before 7:30 PM",
    "rule_text": "Finish dinner by 7:30 PM at least 5 nights/week",
    "hypothesis": "Earlier digestion may improve sleep depth and overnight resting HR.",
    "target_metric": "sleep_hours",
    "target_direction": "higher",
    "auto_detect_rule": "dinner_before_1930",
    "outcome_lag_days": 1,
    "duration_days": 14
  }
}
```
Allowed `action` values and payload keys:
- `start_experiment`: `title`, `rule_text`, `hypothesis`, `target_metric` (`sleep_hours`|`sleep_quality`|`awakenings`|`hrv_ms`|`resting_hr`|`bp_systolic`|`bp_diastolic`|`weight_lb`|`energy`|`mood`|`stress`|`active_min`|`symptom_count`), `target_direction` (`higher`|`lower`), `auto_detect_rule` (`""`|`no_caffeine_after_13`|`no_caffeine_after_14`|`no_alcohol`|`walk_30m`|`activity_30m`|`dinner_before_1930`|`protein_100g`|`sodium_under_2300`|`sleep_7h`), `outcome_lag_days` (`0` = same-day, `1` = next-morning/overnight), `duration_days`, optional `baseline_days` (`5`–`60`), `regimen_id`, `target_biomarker`
- `save_experiment_idea`: saves a backlog experiment idea to **Ideas / Up Next** without adding it to Today's checklist yet (`title`, `rule_text`, `hypothesis`, `target_metric`, `target_direction`, `auto_detect_rule`, `outcome_lag_days`, `duration_days`, optional `baseline_days`, `regimen_id`, `target_biomarker`)
- `save_protocol`: saves a reference card to **Protocols & Guides** (`title`, `when_to_use`, `body_md`, `tags`)
- `graduate_intervention`: `intervention_id`, `proven_effect_summary`, `outcome_notes`
- `update_intervention`: `intervention_id`, optional `title`, `rule_text`, `hypothesis`, `status` (`testing`|`playbook`|`idea`|`paused`|`archived`), `target_metric`, `target_direction` (`higher`|`lower`), `auto_detect_rule`, `outcome_lag_days` (`0`–`3`), `start_date` (`YYYY-MM-DD`), `planned_end_date` (`YYYY-MM-DD`), `duration_days` (`3`–`180`, recomputes `planned_end_date`), `baseline_days` (`5`–`60`), `regimen_id`, `target_biomarker`, `proven_effect_summary`, `outcome_notes`
- `add_doctor_question`: `question`
- `update_health_notes`: `health_notes` (full updated notes text or `append_note`)
- `add_med_regimen`: `name`, `kind` (`medication`|`supplement`), `dose`, `schedule_slot` (`morning`|`evening`|`bedtime`|`with_meals`|`weekly`|`prn`), `schedule_day` (`monday`..`sunday` when `weekly`), optional `intended_effect`, `notes`
- `update_med_regimen`: update an existing medication or supplement from `/workspace/meds_and_labs.json` (use for supplement titrations/stops or recording a clinician-directed change — never tell the user to alter a prescription on their own): `med_id`, optional `name`, `kind` (`medication`|`supplement`), `dose`, `effective_on` (`YYYY-MM-DD`, appends a dated `med_dose_history` step when `dose` changes), `schedule_slot` (`morning`|`evening`|`bedtime`|`with_meals`|`weekly`|`prn`), `schedule_day` (`monday`..`sunday` when `weekly`), `active` (`true`|`false`), `started_on` (`YYYY-MM-DD`), `ended_on` (`YYYY-MM-DD`), `intended_effect`, `change_note`, `notes`
- `log_checkin_items`: batch-log items the user shared in conversation (`local_date`, optional `entries` array matching Omni-Log entry shape, optional `entry_updates` array `[{entry_id, title, metrics, tags, notes, occurred_at}]` to patch an existing entry from today in place — e.g. adding missing `duration_min` to a logged workout instead of duplicating it, optional `vitals` array for `bp`/`weight`/`sleep`, optional `checkin` object `{energy, notes}` with `energy` 1–5 — omit `mood`/`stress` unless explicitly mentioned, optional `med_stacks` array like `["evening"]` or `["bedtime"]`, optional `med_events` array, optional `intervention_checkins` array `[{intervention_id, title, status: "done"|"missed"|"partial", notes}]`). Always group everything from a check-in reply into ONE clean `log_checkin_items` proposal card so the user can commit it in 1 click!
- `set_nudge`: add a brief temporary reminder chip on the user's Today & Log page (`text` <= 70 chars, optional `prefill` like `"BP "` or `"Weight "`, optional `days` default 7)

"""

    bp_7d_str = (
        f"{kpis.get('bp_sys_7d')}/{kpis.get('bp_dia_7d')}"
        if (kpis.get("bp_sys_7d") is not None and kpis.get("bp_dia_7d") is not None)
        else "N/A"
    )
    snapshot = f"""## Live Health Snapshot ({dashboard.get('today')})
- **7d KPIs:** Weight={kpis.get('latest_weight_lb')} lb (7d MA {kpis.get('weight_ma7_lb')}, Δ {kpis.get('weight_delta_7d_lb')}), 7d Avg BP={bp_7d_str}, 7d Avg Sleep={kpis.get('sleep_7d_hrs')}h, 7d Active={kpis.get('active_7d_min')} min, 7d Energy={kpis.get('energy_7d')}/5
- **Goals:** {profile.get('goals_text') or 'Not set'}
- **Health Notes:** {profile.get('health_notes') or 'None'}

### Active Playbook ("What Works")
{playbook_lines}

### Regression / Drift Alerts
{reg_lines}

### Running Experiments (Testing Now)
{testing_lines}

### Saved Experiment Ideas (Up Next)
{ideas_lines}

### Saved Protocols & Reference Guides
{protocols_lines}

### Tried & Archived (Do Not Blindly Re-Suggest)
{archived_lines}

### Deterministic Correlations Detected
{corr_lines}
"""

    custom_section = ""
    clean_custom = (custom_prompt or "").strip()
    if clean_custom:
        custom_section = f"\n## Custom User Instructions\n{clean_custom}\n"

    extra_section = f"\n{extra_context.strip()}\n" if (extra_context or "").strip() else ""

    return f"{header}{snapshot}{extra_section}{custom_section}\n## User Question\n{user_message}\n"


def build_today_checkin_context(dashboard: dict[str, Any]) -> str:
    """Compact deterministic context of today's logged entries (with IDs) for check-in follow-ups & Review Day."""
    today_str = str(dashboard.get("today") or "")
    ts = dashboard.get("today_summary") or {}
    rb = dashboard.get("routine_baseline") or {}
    entries = ts.get("entries_logged") or []
    entry_lines = (
        "\n".join(
            f"- [{e.get('id') or 'entry'}] {e.get('time') or '--:--'} ({e.get('type')}) {e.get('title')}"
            + (f" [{e['meal_slot']}]" if e.get("meal_slot") else "")
            + (
                f" — duration_min={e['duration_min']}"
                if e.get("type") == "activity"
                else ""
            )
            for e in entries
        )
        or "- None logged yet today."
    )
    due_meds = ", ".join(f"{m['label']} ({m['remaining']} untaken)" for m in (ts.get("due_med_stacks") or [])) or "None"
    open_habits = ", ".join(
        f"[{h['id']}] {h['title']}" for h in (ts.get("checkin_habits") or ts.get("pending_habits") or [])
    ) or "None"
    win = int(rb.get("window_days") or 14)
    return (
        f"## Today's Check-In Context ({today_str})\n"
        f"- **Totals:** {ts.get('meal_count', 0)} meals (~{ts.get('kcal_est', 0)} kcal, "
        f"{ts.get('protein_g', 0)}g protein, {ts.get('fiber_g', 0)}g fiber, {ts.get('sodium_mg', 0)} mg sodium), "
        f"Active={ts.get('active_min', 0)} min, Caffeine={ts.get('caffeine_mg', 0)} mg, "
        f"Alcohol={ts.get('std_drinks', 0)} std drinks, "
        f"Energy={'not logged' if ts.get('energy') is None else str(ts.get('energy')) + '/5'}\n"
        f"- **Due Med Stacks:** {due_meds}\n"
        f"- **Open Habits:** {open_habits}\n"
        f"- **14d Rhythm ({rb.get('logged_days', 0)}/{win}d):** BP {rb.get('bp_days', 0)}d "
        f"(PM {rb.get('bp_pm_days', 0)}d), Weight {rb.get('weight_days', 0)}d, Sleep {rb.get('sleep_days', 0)}d, "
        f"Activity {rb.get('activity_days', 0)}d\n"
        f"- **Today's Entries (use `entry_updates` with `[id]` to patch an existing entry rather than duplicating it):**\n"
        f"{entry_lines}\n"
    )


def build_instant_checkin_content(
    *,
    profile: dict[str, Any],
    dashboard: dict[str, Any],
    current_time_str: str = "",
) -> tuple[str, list[dict[str, Any]]]:
    """Deterministically build an instant, compact overview table and 1-tap Yes/No check-in cards (no LLM wait)."""
    today_str = str(dashboard.get("today") or "")
    ts = dashboard.get("today_summary") or {}
    units = str(profile.get("units") or "us").lower()

    # 1. Sleep & Vitals row
    vital_bits: list[str] = []
    if ts.get("sleep_hours") is not None:
        vital_bits.append(f"{round(float(ts['sleep_hours']), 1):g}h sleep")
    if ts.get("bp_systolic") is not None and ts.get("bp_diastolic") is not None:
        vital_bits.append(f"BP {round(float(ts['bp_systolic']))}/{round(float(ts['bp_diastolic']))}")
    if ts.get("weight_lb") is not None:
        w_lb = float(ts["weight_lb"])
        if units == "metric":
            vital_bits.append(f"{round(w_lb / 2.20462, 1):g} kg")
        else:
            vital_bits.append(f"{round(w_lb, 1):g} lb")
    vitals_val = " · ".join(vital_bits) if vital_bits else "None logged"

    # 2. Nutrition row
    meals = int(ts.get("meal_count") or 0)
    kcal = int(ts.get("kcal_est") or 0)
    pro = int(round(float(ts.get("protein_g") or 0)))
    fib = int(round(float(ts.get("fiber_g") or 0)))
    sod = int(round(float(ts.get("sodium_mg") or 0)))
    if meals > 0 or kcal > 0:
        nut_bits = []
        if kcal > 0:
            nut_bits.append(f"~{kcal:,} kcal")
        nut_bits.append(f"{pro}g P")
        nut_bits.append(f"{fib}g F")
        if sod > 0:
            nut_bits.append(f"{sod:,} mg Na")
        meal_note = f" ({meals} {'meal' if meals == 1 else 'meals'})" if meals > 0 else ""
        nutrition_val = " · ".join(nut_bits) + meal_note
    else:
        nutrition_val = "None logged"

    # 3. Activity row
    act_entries = [e for e in (ts.get("entries_logged") or []) if e.get("type") == "activity"]
    active_min = int(ts.get("active_min") or 0)
    if act_entries:
        titles = ", ".join(str(e.get("title") or "Activity") for e in act_entries[:2])
        if len(act_entries) > 2:
            titles += f" +{len(act_entries) - 2}"
        activity_val = f"{active_min}m ({titles})" if active_min > 0 else f"{titles} (0m recorded)"
    elif active_min > 0:
        activity_val = f"{active_min}m active"
    else:
        activity_val = "None logged"

    # 4. Meds & Drinks row
    meds_taken = ts.get("meds_taken") or []
    caf = int(ts.get("caffeine_mg") or 0)
    drinks = float(ts.get("std_drinks") or 0)
    md_bits: list[str] = []
    if meds_taken:
        shown = ", ".join(meds_taken[:2])
        if len(meds_taken) > 2:
            shown += f" +{len(meds_taken) - 2}"
        md_bits.append(shown)
    if caf > 0:
        md_bits.append(f"{caf} mg caf")
    md_bits.append("0 drinks" if drinks == 0 else f"{drinks:g} {'drink' if drinks == 1 else 'drinks'}")
    meds_drinks_val = " · ".join(md_bits)

    rows = [
        ("Sleep & Vitals", vitals_val),
        ("Nutrition", nutrition_val),
        ("Activity", activity_val),
        ("Meds & Drinks", meds_drinks_val),
    ]
    if ts.get("energy") is not None:
        rows.append(("Energy", f"{float(ts['energy']):g}/5"))

    def _esc(val: str) -> str:
        return val.replace("|", "\\|").replace("\n", " ")

    table_lines = [
        "| Today | Summary |",
        "| --- | --- |",
        *(f"| **{_esc(k)}** | {_esc(v)} |" for k, v in rows),
    ]
    content_md = "\n".join(table_lines)

    # Turn-1 1-tap Yes/No proposal cards for due med stacks & open habits
    proposals: list[dict[str, Any]] = []
    for st in (ts.get("due_med_stacks") or [])[:3]:
        slot = str(st.get("slot") or "").strip().lower()
        sched_day = str(st.get("schedule_day") or "").strip().lower()
        label = str(st.get("label") or f"{slot.replace('_', ' ').title()} Medications")
        rem = int(st.get("remaining") or 1)
        short_label = label.replace(" Medications", " meds")
        proposals.append(
            {
                "action": "log_checkin_items",
                "title": f"Took {short_label}?",
                "summary": f"Mark {rem} remaining {'dose' if rem == 1 else 'doses'} taken for {today_str}.",
                "payload": {
                    "local_date": today_str,
                    "med_stacks": [{"schedule_slot": slot, "schedule_day": sched_day}],
                },
                "meta": {"confirm_style": "yes_no", "checkin_card": True},
            }
        )

    raw_open_habits = ts.get("checkin_habits")
    open_habits = raw_open_habits if isinstance(raw_open_habits, list) else (ts.get("pending_habits") or [])
    for h in open_habits[:4]:
        hid = str(h.get("id") or "").strip()
        htitle = str(h.get("title") or "Habit").strip()
        is_on_track = h.get("today_status") == "on_track"
        proposals.append(
            {
                "action": "log_checkin_items",
                "title": f"{htitle}?",
                "summary": (
                    f"On track so far — confirm done for {today_str}."
                    if is_on_track
                    else f"Mark done for {today_str}."
                ),
                "payload": {
                    "local_date": today_str,
                    "intervention_checkins": [{"intervention_id": hid, "title": htitle, "status": "done"}],
                },
                "meta": {"confirm_style": "yes_no", "checkin_card": True},
            }
        )

    return content_md, proposals


def build_daily_checkin_prompt(
    *,
    profile: dict[str, Any],
    dashboard: dict[str, Any],
    current_time_str: str = "",
    custom_prompt: str = "",
) -> str:
    """Build a warm, concise, low-friction End-of-Day Check-In prompt for the AI Health Advisor."""
    today_str = str(dashboard.get("today") or "")
    ts = dashboard.get("today_summary") or {}
    rb = dashboard.get("routine_baseline") or {}
    entries_logged = ts.get("entries_logged") or []
    vitals_logged = ts.get("vitals_logged") or []
    due_meds = ts.get("due_med_stacks") or []
    pending_habits = ts.get("pending_habits") or []

    entry_lines = (
        "\n".join(
            f"- {e.get('time') or '--:--'} [{e.get('type')}] {e.get('title')}"
            + (f" ({e['meal_slot']})" if e.get("meal_slot") else "")
            for e in entries_logged
        )
        or "- None logged yet today."
    )

    def _fmt_vital(v: dict[str, Any]) -> str:
        vt = v.get("type")
        t = v.get("time") or "--:--"
        if vt == "bp":
            return f"- {t} [BP {v.get('time_of_day') or ''}] {v.get('systolic')}/{v.get('diastolic')} mmHg"
        if vt == "weight":
            return f"- {t} [Weight] {v.get('weight_lb')} lb"
        if vt == "sleep":
            return f"- {t} [Sleep] {v.get('sleep_hours')} hrs"
        if vt == "checkin":
            bits = []
            if v.get("energy") is not None:
                bits.append(f"energy={v.get('energy')}/5")
            if v.get("mood") is not None:
                bits.append(f"mood={v.get('mood')}/5")
            if v.get("stress") is not None:
                bits.append(f"stress={v.get('stress')}/5")
            return f"- {t} [Check-in] " + (", ".join(bits) or "logged")
        return f"- {t} [{vt}]"

    vital_lines = "\n".join(_fmt_vital(v) for v in vitals_logged) or "- None logged yet today."
    meds_taken = ts.get("meds_taken") or []
    meds_taken_str = ", ".join(meds_taken) if meds_taken else "None logged yet today"
    totals_line = (
        f"Meals={ts.get('meal_count', 0)} (~{ts.get('kcal_est', 0)} kcal, "
        f"{ts.get('protein_g', 0)}g protein, {ts.get('fiber_g', 0)}g fiber, {ts.get('sodium_mg', 0)} mg sodium), "
        f"Active={ts.get('active_min', 0)} min (walk {ts.get('walk_min', 0)} min), "
        f"Caffeine={ts.get('caffeine_mg', 0)} mg, Alcohol={ts.get('std_drinks', 0)} std drinks, "
        f"Energy={'not logged yet' if ts.get('energy') is None else str(ts.get('energy')) + '/5'}"
    )
    due_med_lines = (
        "\n".join(f"- {m['label']} ({m['remaining']} untaken)" for m in due_meds)
        or "- All due medication stacks logged (or none scheduled)."
    )
    habit_lines = (
        "\n".join(f"- [{h['id']}] {h['title']} ({h['status']})" for h in pending_habits)
        or "- All active habits/experiments checked off or on track."
    )

    win = int(rb.get("window_days") or 14)
    rhythm_summary = (
        f"Over the prior {win} days (logged on {rb.get('logged_days', 0)}/{win} days): "
        f"BP {rb.get('bp_days', 0)}d (AM {rb.get('bp_am_days', 0)}d, PM {rb.get('bp_pm_days', 0)}d), "
        f"Weight {rb.get('weight_days', 0)}d, Sleep {rb.get('sleep_days', 0)}d, "
        f"Meals {rb.get('meal_days', 0)}d, Activity {rb.get('activity_days', 0)}d, "
        f"Energy (1–5) {rb.get('checkin_days', 0)}d."
    )

    energy_question_rule = (
        "- **Always ask for today's Energy level (1–5)** as one of your questions since it hasn't been logged yet today."
        if ts.get("energy") is None
        else f"- Today's Energy ({ts.get('energy')}/5) is already logged, so no need to ask again."
    )

    checkin_msg = f"""Run my quick **Evening Check-In** for **{today_str}** (current local time: `{current_time_str or 'evening'}`).

## What I Already Logged Today
- **Daily Totals:** {totals_line}
- **Medications Taken:** {meds_taken_str}

### Entries
{entry_lines}

### Vitals & Check-In
{vital_lines}

### Untaken Scheduled Med Stacks
{due_med_lines}

### Pending Habits / Active Experiments
{habit_lines}

## My 14-Day Usual Logging Rhythm
{rhythm_summary}

## Instructions for This Check-In
1. Keep your response **warm, scannable, and phone-friendly** (~120–210 words — no long essays, and no need to run Python unless something surprising stands out).
2. Start with a crisp **Today's Rundown** (3–5 short bullets summarizing what was logged today: vitals/sleep, meals & rough totals, activity, caffeine/alcohol, and meds/habits).
3. Then include a short **Quick Wrap-Up** section with 2–4 numbered questions:
   {energy_question_rule}
   - Do **not** ask for Mood or Stress unless I bring them up myself.
   - Ask only about 1–3 likely missed items based on **my own 14-day rhythm**, untaken meds, or active habits/experiments (e.g., dinner if missing, evening BP if regularly tracked, untaken evening meds, or active experiment check-off).
4. End with a 1-line invite: *"Reply casually in one message and I'll bundle everything into a 1-click Save card."*
5. **When I reply** in this thread with answers (energy 1–5, meals, BP, weight, sleep, meds taken, or habit check-offs), parse them cleanly and emit **ONE** `log_checkin_items` `health-proposal` block containing all items for `{today_str}` (putting energy in `checkin: {{"energy": N}}` and omitting mood/stress unless I explicitly shared them) so I can log them in 1 click! (Do NOT emit a `log_checkin_items` block on this opening prompt before I answer.)"""

    return build_advisor_prompt(
        user_message=checkin_msg,
        profile=profile,
        dashboard=dashboard,
        is_followup=False,
        custom_prompt=custom_prompt,
    )


def build_weekly_review_prompt(
    *,
    profile: dict[str, Any],
    dashboard: dict[str, Any],
    custom_prompt: str = "",
) -> str:
    return build_advisor_prompt(
        user_message=(
            "Generate my concise **Weekly Health Review** covering the last 7 days vs. the prior 2 weeks. "
            "Include:\n"
            "1. **Key Trends** (weight, BP, sleep, activity, ballpark nutrition/caffeine/alcohol)\n"
            "2. **Playbook & Regression Check** (celebrate consistent proven habits, highlight any slipping habit and its metric impact)\n"
            "3. **Active Experiment Check** (baseline vs. current delta — note if ready to graduate or adjust)\n"
            "4. **One Focus for Next Week** (concrete, sustainable next step — consider promoting an item from Saved Experiment Ideas if ready, and emit a `health-proposal` card when an experiment, idea, protocol, or graduation makes sense).\n"
            "Run Python on `/workspace/health_daily.csv` so every number is exact."
        ),
        profile=profile,
        dashboard=dashboard,
        is_followup=False,
        custom_prompt=custom_prompt,
    )


def extract_proposals_from_response(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Strip fenced `health-proposal` blocks from assistant Markdown and return (clean_text, proposals)."""
    from app.proposals import ALLOWED_HEALTH_PROPOSAL_ACTIONS, PROPOSAL_FENCE_TAG
    from toolbox_core.proposals import extract_proposals_from_text

    if not text:
        return "", []
    cleaned, raw_proposals, _malformed = extract_proposals_from_text(text, PROPOSAL_FENCE_TAG)
    proposals = [p for p in raw_proposals if p.get("action") in ALLOWED_HEALTH_PROPOSAL_ACTIONS]
    return cleaned, proposals
