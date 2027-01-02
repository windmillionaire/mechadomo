from __future__ import annotations

from typing import Any

from app.analytics.nudges import format_due_med_names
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
    active_trackers: list[dict[str, Any]] | None = None,
    has_image: bool,
    image_filename: str = "",
    has_lab_text: bool = False,
    lab_text: str = "",
    pdf_filename: str = "",
) -> str:
    meds_list = ", ".join(f"{m['name']} ({m.get('dose', '')})".strip() for m in active_meds[:20]) or "None saved"
    tracker_bits: list[str] = []
    for t in (active_trackers or [])[:20]:
        if not t.get("active", True):
            continue
        ttype = t.get("input_type", "scale")
        if ttype == "scale":
            smax = t.get("scale_max", 5)
            lbls = t.get("scale_labels") or {}
            anchors = "/".join(f"{k}={lbls[k]}" for k in sorted(lbls.keys(), key=lambda x: int(x)) if lbls.get(k))
            tracker_bits.append(f"{t['label']} [key={t['key']}, scale 1-{smax}: {anchors}]")
        elif ttype == "number":
            u = f" ({t['unit']})" if t.get("unit") else ""
            tracker_bits.append(f"{t['label']} [key={t['key']}, number{u}]")
        else:
            tracker_bits.append(f"{t['label']} [key={t['key']}, boolean 1/0]")
    trackers_list = "; ".join(tracker_bits) or "None saved"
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
  "tracker_logs": [],
  "summary": "Short 1-line summary of what was extracted"
}}
```"""

    return f"""You are a fast, pragmatic personal health log parser. Convert the user's quick-log text and/or attached file into clean structured JSON.

## Context
- Current local date (upload/log date): `{default_date}`
- Current local timestamp: `{default_occurred_at}` (timezone: `{timezone}`, preferred units: `{units}`)
- User's active meds/supplements: {meds_list}
- User's active custom trackers: {trackers_list}

## User Input Text
{text or "(No text — extract entirely from the attached image/file.)"}
{media_instructions}
## Parsing Rules
1. Split compound inputs into separate typed items (e.g., `"French dip sandwich, afternoon latte, half hour walk, BP 128/82"` -> 1 `meal` entry, 1 `caffeine` entry, 1 `activity` entry, and 1 `bp` vital).
2. For **meals** (`entry_type: "meal"`): provide a clean readable `title`, `meal_slot` (`breakfast` | `lunch` | `dinner` | `snack`), 2-5 qualitative `tags` (lowercase snake_case like `beef`, `high_protein`, `refined_carbs`, `high_sodium`, `vegetables`, `whole_foods`, `restaurant`, `sweet`, `dairy`), and **rough realistic ballpark** `metrics`: `kcal`, `protein_g`, `fiber_g`, `sodium_mg`, `sugar_g`. Never refuse or ask clarifying questions — estimate sensibly and set `confidence` (`high` | `medium` | `low`).
3. For **caffeine** (`entry_type: "caffeine"`): estimate `caffeine_mg` (e.g., coffee ~120, espresso/latte ~100, tea ~50) and preserve accurate `occurred_at` time (critical for sleep correlations!). If it's a sugary/milky coffee drink like a latte, you may also include `kcal`.
4. For **alcohol** (`entry_type: "alcohol"`): estimate `std_drinks` (e.g., 1 regular beer/wine = 1.0, 1 craft IPA = 1.2) and `kcal`.
5. For **other substances** (`entry_type: "substance"`): non-prescription/recreational substances such as cannabis/weed/pot/THC/CBD edibles, nicotine/vape/gum, kratom, etc. Provide a clean `title` (e.g. `"Cannabis (smoked)"`, `"THC gummy 5 mg"`), concise `tags` (e.g. `["cannabis", "thc", "smoked"]`), and `metrics` with canonical `substance_name` (lowercase snake_case like `"cannabis"` or `"nicotine"`) plus optional `dose_mg` or `amount` + `unit`. Preserve exact `occurred_at` time.
6. For **activities** (`entry_type: "activity"`): extract `duration_min`, `intensity` (`light` | `moderate` | `vigorous`), and optional `distance_mi`, `active_kcal`, `avg_hr`.
7. For **symptoms** (`entry_type: "symptom"`): extract `severity_1_5` (1-5) and concise tags (e.g. `headache`, `reflux`, `woke_at_3am`, `soreness`).
8. For **vitals** (`vitals` array): `vital_type` must be one of `weight`, `bp`, `sleep`. Put all numeric fields directly as top-level keys on each vital object (NEVER nested inside `metrics`), along with `local_date` (`YYYY-MM-DD`), `recorded_at` (`YYYY-MM-DDTHH:MM`), `time_of_day` (`am` | `pm`), and optional `notes`:
   - `weight`: `weight_lb` (always convert kg to lb via `kg * 2.20462`), optional `body_fat_pct`
   - `bp`: `systolic` (integer mmHg), `diastolic` (integer mmHg), optional `pulse` (integer bpm)
   - `sleep`: `sleep_hours` (float), optional `sleep_quality` (1-5), `bedtime` (`HH:MM`), `wake_time` (`HH:MM`), `awakenings` (int), `hrv_ms` (float), `resting_hr` (int)
9. For **medications** mentioned as taken/skipped — BOTH regular regimen meds AND one-off / PRN meds (`"took 400mg ibuprofen"`, `"took 5mg Ambien"`, `"took a sleeping pill"`, `"took Tums"`) — output in `med_events` with `med_name`, `dose`, `schedule_slot` (`"prn"` for one-offs), `local_date`, `taken_at`, `status`, and optional `notes`.
10. For **active custom trackers** (`tracker_logs` array): ONLY if the user's text clearly reports a reading for one of the **User's active custom trackers** listed above (e.g. `"energy 4/5"`, `"energy feels steady"`, `"24oz water"`), output `{{"tracker_key": "<key>", "value_num": <number>, "local_date": "{default_date}", "occurred_at": "{default_occurred_at}", "note": ""}}`. Never invent a `tracker_key` that is not in the active list!
11. For **bloodwork / lab reports** (`labs` array) — **Lab Report Extraction Rules**:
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
    linked_trials = [
        i for i in (dashboard.get("interventions") or []) if str(i.get("regimen_id") or "").strip()
    ]
    proven_trials = [i for i in linked_trials if i["status"] == "playbook"]
    testing_trials = [i for i in linked_trials if i["status"] == "testing"]
    archived_trials = [i for i in linked_trials if i["status"] in {"archived", "paused"}]
    linked_ids = {i["id"] for i in linked_trials}
    regressions = [
        r for r in (dashboard.get("regression_alerts") or []) if r.get("intervention_id") in linked_ids
    ]
    corrs = dashboard.get("correlations") or []

    proven_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** (regimen_id={i['regimen_id']}; 7d: {i['adherence_7d_done']}/{i['adherence_7d_total']}, proven: {i.get('proven_effect_summary') or 'active'})"
        for i in proven_trials
    ) or "- None yet."

    testing_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** (regimen_id={i['regimen_id']}, since {i['start_date']}, target {i['metric_label']}{' +1d lag' if i.get('outcome_lag_days') else ''}: baseline={i['baseline_avg']} vs during={i['during_avg']}, delta={i['delta']} {i['metric_unit']}, 7d={i['adherence_7d_done']}/{i['adherence_7d_total']})"
        for i in testing_trials
    ) or "- None currently testing."

    archived_lines = "\n".join(
        f"- [{i['id']}] **{i['title']}** ({i['status']}): {i.get('outcome_notes') or i.get('proven_effect_summary') or 'stopped'}"
        for i in archived_trials
    ) or "- None."

    reg_lines = "\n".join(f"- {r['title']}: {r['message']}" for r in regressions) or "- None."
    corr_lines = "\n".join(f"- {c['summary']}" for c in corrs[:6]) or "- Not enough days logged yet for guarded correlations."
    custom_trackers = dashboard.get("custom_trackers") or []
    tracker_lines = "\n".join(
        f"- [{t['id']}] **{t['label']}** (key=`{t['key']}`, {t['input_type']}"
        + (f" 1-{t.get('scale_max', 5)}" if t.get("input_type") == "scale" else (f" {t['unit']}" if t.get("unit") else ""))
        + f", {t.get('cadence', 'daily')}, rollup={t.get('aggregation', 'avg')}, active={t.get('active', True)}, 7d avg={t.get('avg_7d')})"
        for t in custom_trackers
    ) or "- None configured."

    header = "" if is_followup else """You are the user's private, evidence-based **AI Health Advisor**. You have Python access to their exact personal health data exported into `/workspace`:
- `/workspace/health_daily.csv` (daily aggregated vitals, sleep, BP AM/PM, weight & 7d MA, kcal/protein/fiber/sodium/caffeine/alcohol/substances, active/walk minutes, and `tracker_<key>` custom tracker columns)
- `/workspace/health_entries.csv` (individual meals, activities, caffeine, alcohol, substances, symptoms with timestamps & tags)
- `/workspace/vitals.csv` (raw weight, BP, sleep records)
- `/workspace/tracker_logs.csv` and `/workspace/custom_trackers.json` (user's ongoing custom telemetry trackers and timestamped readings)
- `/workspace/interventions.json` (regimen-linked medication/supplement trials and outcomes)
- `/workspace/meds_and_labs.json` (active & historical medications/supplements, dose history, recent med events including PRN/one-offs, and bloodwork lab results)
- `/workspace/profile.json` (goals, clinical targets, Health Notes, and queued doctor questions)

## Clinical & Analytical Guardrails
1. **Use real data:** When asked about sleep, weight, BP, labs, medications, custom trackers, or correlations, run a quick Python script over `/workspace/health_daily.csv`, `/workspace/health_entries.csv`, `/workspace/tracker_logs.csv`, and `/workspace/meds_and_labs.json` to compute actual averages, lag effects, and before/after splits. Cite sample sizes (`n=...`) and distinguish solid patterns from noisy small-sample hints.
2. **Safe medical framing:** Focus recommendations on evidence-based nutrition, sleep, activity, medication adherence, and clinical follow-up. **Never** tell the user to stop or change a prescription medication dose on their own — instead frame medication/lab observations as concrete **"questions to bring to your doctor"** (and offer an `add_doctor_question` proposal). If you see BP readings `≥180/120`, highlight them clearly as warranting prompt clinical evaluation.
3. **Domain boundaries, Custom Trackers & Regimen-Linked Trials:**
   - Health Tracker is the user's **body telemetry & clinical ledger** (meals, vitals, substances, medications/supplements, labs, regimen-linked med trials, and ongoing **Custom Trackers**).
   - **Guided Custom Trackers:** When the user says they want to track an ongoing body metric (e.g., *"I'd like to track my energy throughout the day"*, *"track knee soreness"*, *"track hydration"*), keep your reply concise (2–4 short sentences), recommend the simplest high-signal measurement (`scale` 1–3 or 1–5 with crisp anchors, `number` + unit, or `boolean`; `multi_daily` for intra-day curves like energy vs `daily` vs `as_needed`; sensible daily `aggregation`), and emit a 1-click `create_tracker` proposal right away. Mention briefly that any custom tracker saved here syncs automatically to **Habits** if they ever want to run an experiment against it.
   - **Keep experiments in Habits:** General lifestyle habits and standalone N-of-1 behavioral experiments belong in the companion **Habits** app — do **not** propose standalone unlinked lifestyle experiments here. (Health Tracker's `start_experiment` is strictly for regimen-linked medication/supplement trials requiring a `regimen_id`.)
   - Respect **Proven Regimen Trials**, flag any **Adherence Drift Alerts** gently, and never blindly re-suggest a **Paused / Archived Trial** unless asked.

## 1-Click Proposal Format
Whenever you recommend creating/updating a custom tracker, starting/updating a regimen-linked trial, updating a medication/supplement regimen, adding a Doctor Question, updating Health Notes, logging items, or adding a Today reminder chip, include a fenced `health-proposal` JSON block at the end of your reply:
```health-proposal
{
  "action": "create_tracker",
  "title": "Add tracker: Energy (1–5, multi-daily)",
  "summary": "Quick 1-tap energy check-ins throughout the day, rolled up by daily average and time-of-day curve.",
  "payload": {
    "label": "Energy",
    "key": "energy",
    "description": "Track energy levels throughout the day.",
    "input_type": "scale",
    "scale_max": 5,
    "scale_labels": {"1": "Drained", "2": "Low", "3": "Steady", "4": "Good", "5": "High"},
    "cadence": "multi_daily",
    "aggregation": "avg",
    "good_dir": "higher",
    "prompt_in_checkin": true
  }
}
```
Allowed `action` values and payload keys:
- `create_tracker`: create an ongoing custom telemetry tracker (`label`, optional `key`, `description`, `input_type`: `scale`|`number`|`boolean`, `scale_max`: `3`|`5`, `scale_labels`: `{"1":"...",...}`, `unit`, `cadence`: `multi_daily`|`daily`|`as_needed`, `aggregation`: `avg`|`sum`|`max`|`latest`|`any`, `good_dir`: `higher`|`lower`|`neutral`, `prompt_in_checkin`: bool)
- `update_tracker`: update/pause an existing custom tracker (`tracker_id` or `key`, plus any editable fields above or `active`: bool)
- `start_experiment`: start a **regimen-linked** trial (`regimen_id` **required** — must match an `id` in `/workspace/meds_and_labs.json`), `title`, `rule_text`, `hypothesis`, `target_metric` (`sleep_hours`|`sleep_quality`|`awakenings`|`hrv_ms`|`resting_hr`|`bp_systolic`|`bp_diastolic`|`weight_lb`|`active_min`|`symptom_count`), `target_direction` (`higher`|`lower`), `outcome_lag_days` (`0` = same-day, `1` = next-morning/overnight), `duration_days`, optional `baseline_days` (`5`–`60`), `target_biomarker`
- `graduate_intervention`: mark a winning regimen-linked trial as Proven (`intervention_id`, `proven_effect_summary`, `outcome_notes`)
- `update_intervention`: `intervention_id`, optional `title`, `rule_text`, `hypothesis`, `status` (`testing`|`playbook`|`paused`|`archived`), `target_metric`, `target_direction` (`higher`|`lower`), `outcome_lag_days` (`0`–`3`), `start_date` (`YYYY-MM-DD`), `planned_end_date` (`YYYY-MM-DD`), `duration_days` (`3`–`180`, recomputes `planned_end_date`), `baseline_days` (`5`–`60`), `regimen_id`, `target_biomarker`, `proven_effect_summary`, `outcome_notes`
- `add_doctor_question`: `question`
- `update_health_notes`: `health_notes` (full updated notes text or `append_note`)
- `add_med_regimen`: `name`, `kind` (`medication`|`supplement`), `dose`, `schedule_slot` (`morning`|`evening`|`bedtime`|`with_meals`|`weekly`|`prn`), `schedule_day` (`monday`..`sunday` when `weekly`), optional `intended_effect`, `notes`
- `update_med_regimen`: update an existing medication or supplement from `/workspace/meds_and_labs.json` (use for supplement titrations/stops or recording a clinician-directed change — never tell the user to alter a prescription on their own): `med_id`, optional `name`, `kind` (`medication`|`supplement`), `dose`, `effective_on` (`YYYY-MM-DD`, appends a dated `med_dose_history` step when `dose` changes), `schedule_slot` (`morning`|`evening`|`bedtime`|`with_meals`|`weekly`|`prn`), `schedule_day` (`monday`..`sunday` when `weekly`), `active` (`true`|`false`), `started_on` (`YYYY-MM-DD`), `ended_on` (`YYYY-MM-DD`), `intended_effect`, `change_note`, `notes`
- `log_checkin_items`: batch-log items the user shared in conversation (`local_date`, optional `entries` array matching Omni-Log entry shape, optional `entry_updates` array `[{entry_id, title, metrics, tags, notes, occurred_at}]`, optional `vitals` array for `bp`/`weight`/`sleep`, optional `med_stacks` array, optional `med_events` array, optional `tracker_logs` array `[{tracker_key, value_num, occurred_at, note}]`). Always group everything into ONE clean `log_checkin_items` proposal card so the user can commit it in 1 click!
- `set_nudge`: add a brief temporary reminder chip on the user's Today & Log page (`text` <= 70 chars, optional `prefill` like `"BP "` or `"Weight "`, optional `days` default 7)

"""

    bp_7d_str = (
        f"{kpis.get('bp_sys_7d')}/{kpis.get('bp_dia_7d')}"
        if (kpis.get("bp_sys_7d") is not None and kpis.get("bp_dia_7d") is not None)
        else "N/A"
    )
    snapshot = f"""## Live Health Snapshot ({dashboard.get('today')})
- **7d KPIs:** Weight={kpis.get('latest_weight_lb')} lb (7d MA {kpis.get('weight_ma7_lb')}, Δ {kpis.get('weight_delta_7d_lb')}), 7d Avg BP={bp_7d_str}, 7d Avg Sleep={kpis.get('sleep_7d_hrs')}h, 7d Active={kpis.get('active_7d_min')} min
- **Goals:** {profile.get('goals_text') or 'Not set'}
- **Health Notes:** {profile.get('health_notes') or 'None'}

### Proven Regimen Trials
{proven_lines}

### Adherence Drift Alerts
{reg_lines}

### Active Regimen Trials (Testing Now)
{testing_lines}

### Paused & Archived Trials (Do Not Blindly Re-Suggest)
{archived_lines}

### Custom Trackers (Ongoing Body Telemetry)
{tracker_lines}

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
    due_meds = (
        ", ".join(
            f"{format_due_med_names(m)[1]} ({m.get('remaining', 1)} untaken)"
            for m in (ts.get("due_med_stacks") or [])
        )
        or "None"
    )
    win = int(rb.get("window_days") or 14)
    return (
        f"## Today's Check-In Context ({today_str})\n"
        f"- **Totals:** {ts.get('meal_count', 0)} meals (~{ts.get('kcal_est', 0)} kcal, "
        f"{ts.get('protein_g', 0)}g protein, {ts.get('fiber_g', 0)}g fiber, {ts.get('sodium_mg', 0)} mg sodium), "
        f"Active={ts.get('active_min', 0)} min, Caffeine={ts.get('caffeine_mg', 0)} mg, "
        f"Alcohol={ts.get('std_drinks', 0)} std drinks\n"
        f"- **Due Meds:** {due_meds}\n"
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

    def _esc(val: str) -> str:
        return val.replace("|", "\\|").replace("\n", " ")

    table_lines = [
        "| Today | Summary |",
        "| --- | --- |",
        *(f"| **{_esc(k)}** | {_esc(v)} |" for k, v in rows),
    ]
    content_md = "\n".join(table_lines)

    # Turn-1 1-tap Yes/No proposal cards for due medication/supplement stacks
    proposals: list[dict[str, Any]] = []
    for st in (ts.get("due_med_stacks") or [])[:3]:
        slot = str(st.get("slot") or "").strip().lower()
        sched_day = str(st.get("schedule_day") or "").strip().lower()
        rem = int(st.get("remaining") or 1)
        _names, display_name, _nudge_lbl = format_due_med_names(st)
        proposals.append(
            {
                "action": "log_checkin_items",
                "title": f"Took {display_name}?",
                "summary": f"Mark {rem} remaining {'dose' if rem == 1 else 'doses'} taken for {today_str}.",
                "payload": {
                    "local_date": today_str,
                    "med_stacks": [{"schedule_slot": slot, "schedule_day": sched_day}],
                },
                "meta": {"confirm_style": "yes_no", "checkin_card": True},
            }
        )

    return content_md, proposals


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
            "1. **Key Trends** (weight, AM/PM BP, sleep, activity, ballpark nutrition/caffeine/alcohol)\n"
            "2. **Medications, Adherence & Linked Trials** (review active regimen adherence, dose changes, and baseline vs. current deltas on regimen-linked trials — note if any trial is ready to mark Proven or adjust)\n"
            "3. **Labs & Clinical Flags** (highlight notable out-of-range biomarkers or symptoms worth discussing with a clinician)\n"
            "4. **One Focus for Next Week** (concrete, sustainable next step — emit a `health-proposal` card when adding a doctor question, updating Health Notes, setting a reminder nudge, or updating/graduating a regimen-linked trial makes sense).\n"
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
