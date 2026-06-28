"""
db/migrate_and_seed.py

One-shot script: creates all workout-repository tables and seeds starter
data for a 5-day intermediate weight-gain plan (full gym).

Requirements:
  SUPABASE_ACCESS_TOKEN in .env  — get from https://supabase.com/dashboard/account/tokens
  SUPABASE_URL in .env           — already present

Run:
  python db/migrate_and_seed.py
"""

import os
import sys
import json
import httpx
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

SUPABASE_URL = os.getenv("SUPABASE_URL", "")
ACCESS_TOKEN = os.getenv("SUPABASE_ACCESS_TOKEN", "")

if not SUPABASE_URL:
    sys.exit("ERROR: SUPABASE_URL not set in .env")
if not ACCESS_TOKEN:
    sys.exit(
        "ERROR: SUPABASE_ACCESS_TOKEN not set in .env\n"
        "Get one from: https://supabase.com/dashboard/account/tokens\n"
        "Then add to .env:  SUPABASE_ACCESS_TOKEN=sbp_xxxx..."
    )

PROJECT_REF = SUPABASE_URL.replace("https://", "").split(".")[0]
MGMT_URL = f"https://api.supabase.com/v1/projects/{PROJECT_REF}/database/query"
HEADERS = {
    "Authorization": f"Bearer {ACCESS_TOKEN}",
    "Content-Type": "application/json",
}


def sql(query: str, label: str = "") -> list[dict]:
    """Execute SQL via Supabase Management API."""
    resp = httpx.post(MGMT_URL, headers=HEADERS, json={"query": query}, timeout=30)
    if resp.status_code >= 400:
        print(f"  ✗ {label or 'SQL'}: {resp.status_code} — {resp.text[:300]}")
        sys.exit(1)
    result = resp.json()
    if label:
        rows = result if isinstance(result, list) else []
        print(f"  ✓ {label}" + (f" → {rows}" if rows else ""))
    return result if isinstance(result, list) else []


# ── 1. Schema migration ──────────────────────────────────────────────────────
print("\n=== Step 1: Create tables ===")

migration_sql = Path(__file__).parent / "workout_repository.sql"
sql(migration_sql.read_text(), "workout_repository.sql applied")

# ── 2. Seed exercises ────────────────────────────────────────────────────────
print("\n=== Step 2: Seed exercises ===")

EXERCISES = [
    # Push
    ("Barbell Bench Press",      "chest",      ["triceps","front_delt"],  "horizontal_press", ["barbell"],              "intermediate", {"shoulder":"low","elbow":"low"},           4, "6-10"),
    ("Incline Dumbbell Press",   "upper_chest",["triceps","front_delt"],  "incline_press",    ["dumbbell"],             "intermediate", {"shoulder":"medium","elbow":"low"},         4, "8-12"),
    ("Cable Fly",                "chest",      ["front_delt"],            "fly",              ["cable_machine"],        "beginner",     {"shoulder":"low","elbow":"low"},            3, "12-15"),
    ("Overhead Press",           "shoulders",  ["triceps","upper_chest"], "vertical_press",   ["barbell","dumbbell"],   "intermediate", {"shoulder":"medium","elbow":"low"},         4, "6-10"),
    ("Lateral Raise",            "side_delt",  [],                        "lateral_raise",    ["dumbbell","cable_machine"],"beginner",  {"shoulder":"low","elbow":"low"},            3, "12-20"),
    ("Tricep Pushdown",          "triceps",    [],                        "pushdown",         ["cable_machine"],        "beginner",     {"elbow":"low","shoulder":"low"},            3, "10-15"),
    ("Overhead Tricep Extension","triceps",    [],                        "overhead_ext",     ["dumbbell","cable_machine"],"beginner",  {"elbow":"low","shoulder":"low"},            3, "10-15"),
    # Pull
    ("Pull-up",                  "back",       ["biceps","rear_delt"],    "vertical_pull",    ["pull_up_bar"],          "intermediate", {"shoulder":"medium","elbow":"low"},         4, "6-10"),
    ("Barbell Row",              "back",       ["biceps","rear_delt"],    "horizontal_pull",  ["barbell"],              "intermediate", {"lower_back":"medium","elbow":"low"},       4, "6-10"),
    ("Cable Row",                "back",       ["biceps"],                "horizontal_pull",  ["cable_machine"],        "beginner",     {"lower_back":"low","elbow":"low"},          3, "10-12"),
    ("Face Pull",                "rear_delt",  ["traps","rotator_cuff"],  "face_pull",        ["cable_machine"],        "beginner",     {"shoulder":"low","elbow":"low"},            3, "15-20"),
    ("Barbell Curl",             "biceps",     ["forearms"],              "curl",             ["barbell"],              "beginner",     {"elbow":"low","shoulder":"low"},            3, "8-12"),
    ("Hammer Curl",              "biceps",     ["brachialis","forearms"], "curl",             ["dumbbell"],             "beginner",     {"elbow":"low","shoulder":"low"},            3, "10-12"),
    # Legs
    ("Romanian Deadlift",        "hamstrings", ["glutes","lower_back"],   "hinge",            ["barbell","dumbbell"],   "intermediate", {"knee":"low","lower_back":"medium"},        4, "8-10"),
    ("Leg Press",                "quads",      ["glutes","hamstrings"],   "leg_press",        ["leg_press_machine"],    "beginner",     {"knee":"medium","lower_back":"low"},        4, "10-15"),
    ("Leg Curl",                 "hamstrings", ["glutes"],                "leg_curl",         ["leg_curl_machine"],     "beginner",     {"knee":"medium","lower_back":"low"},        3, "10-15"),
    ("Leg Extension",            "quads",      [],                        "leg_extension",    ["leg_extension_machine"],"beginner",     {"knee":"high","lower_back":"low"},          3, "12-15"),
    ("Calf Raise",               "calves",     [],                        "calf_raise",       ["barbell","dumbbell","smith_machine"],"beginner",{"knee":"low","ankle":"low"},       4, "15-20"),
    ("Hip Thrust",               "glutes",     ["hamstrings"],            "hip_thrust",       ["barbell","bench"],      "intermediate", {"knee":"low","lower_back":"low"},           4, "10-15"),
    ("Goblet Squat",             "quads",      ["glutes","core"],         "squat",            ["dumbbell","kettlebell"],"beginner",     {"knee":"medium","lower_back":"low"},        3, "12-15"),
]

exercise_ids = {}
for (name, primary, secondary, pattern, equipment, level, joint_stress, sets, reps) in EXERCISES:
    rows = sql(
        f"""
        INSERT INTO exercises (name, primary_muscle, secondary_muscles, movement_pattern,
          equipment, level, joint_stress, default_sets, default_reps)
        VALUES (
          '{name}', '{primary}', ARRAY{secondary!r}::text[],
          '{pattern}', ARRAY{equipment!r}::text[], '{level}',
          '{json.dumps(joint_stress)}'::jsonb, {sets}, '{reps}'
        )
        ON CONFLICT DO NOTHING
        RETURNING id, name
        """,
        f"exercise: {name}",
    )
    if rows:
        exercise_ids[name] = rows[0]["id"]

# Fetch any we skipped due to conflict
existing = sql("SELECT id, name FROM exercises", "fetch existing exercises")
for row in existing:
    exercise_ids.setdefault(row["name"], row["id"])

print(f"\n  Total exercises available: {len(exercise_ids)}")

# ── 3. Seed workout template ─────────────────────────────────────────────────
print("\n=== Step 3: Seed workout template ===")

tmpl_rows = sql(
    """
    INSERT INTO workout_templates
      (template_name, goal, level, days_per_week, equipment_required,
       split_type, target_muscles, contraindications, mentor_name, description)
    VALUES (
      '5-Day Intermediate Weight Gain — PPL+Arms',
      'gain_weight', 'intermediate', 5,
      ARRAY['full_gym']::text[],
      'push_pull_legs_arms',
      ARRAY['chest','back','shoulders','arms','legs','glutes']::text[],
      ARRAY[]::text[],
      'FitAgent',
      '5-day PPL-style hypertrophy split targeting all major muscle groups with progressive overload for intermediate lifters aiming to gain weight/muscle.'
    )
    ON CONFLICT DO NOTHING
    RETURNING id, template_name
    """,
    "template insert",
)

if not tmpl_rows:
    tmpl_rows = sql(
        "SELECT id, template_name FROM workout_templates WHERE template_name = '5-Day Intermediate Weight Gain — PPL+Arms'",
        "template fetch",
    )

template_id = tmpl_rows[0]["id"]
print(f"  Template ID: {template_id}")

# ── 4. Seed template days ────────────────────────────────────────────────────
print("\n=== Step 4: Seed template days ===")

DAYS = [
    (1, "Push — Chest & Triceps"),
    (2, "Pull — Back & Biceps"),
    (3, "Legs — Quads & Glutes"),
    (4, "Push — Shoulders & Arms"),
    (5, "Pull — Back, Rear Delt & Hamstrings"),
]

day_ids = {}
for day_num, focus in DAYS:
    rows = sql(
        f"""
        INSERT INTO workout_template_days (template_id, day_number, focus)
        VALUES ('{template_id}', {day_num}, '{focus}')
        ON CONFLICT DO NOTHING
        RETURNING id, day_number
        """,
        f"day {day_num}: {focus}",
    )
    if rows:
        day_ids[day_num] = rows[0]["id"]

if len(day_ids) < len(DAYS):
    existing_days = sql(
        f"SELECT id, day_number FROM workout_template_days WHERE template_id = '{template_id}'",
        "fetch existing days",
    )
    for row in existing_days:
        day_ids[row["day_number"]] = row["id"]

# ── 5. Seed template exercises ───────────────────────────────────────────────
print("\n=== Step 5: Seed template exercises ===")

def ex_id(name):
    eid = exercise_ids.get(name)
    return f"'{eid}'" if eid else "NULL"

TEMPLATE_EXERCISES = {
    1: [  # Push — Chest & Triceps
        (1, "Barbell Bench Press",      "horizontal_press","chest",       4, "6-10",  120),
        (2, "Incline Dumbbell Press",   "incline_press",   "upper_chest", 4, "8-12",  90),
        (3, "Cable Fly",                "fly",             "chest",       3, "12-15", 60),
        (4, "Tricep Pushdown",          "pushdown",        "triceps",     3, "10-15", 60),
        (5, "Overhead Tricep Extension","overhead_ext",    "triceps",     3, "10-15", 60),
    ],
    2: [  # Pull — Back & Biceps
        (1, "Pull-up",      "vertical_pull",   "back",      4, "6-10",  120),
        (2, "Barbell Row",  "horizontal_pull", "back",      4, "8-10",  120),
        (3, "Cable Row",    "horizontal_pull", "back",      3, "10-12", 90),
        (4, "Face Pull",    "face_pull",       "rear_delt", 3, "15-20", 60),
        (5, "Barbell Curl", "curl",            "biceps",    3, "8-12",  60),
        (6, "Hammer Curl",  "curl",            "biceps",    3, "10-12", 60),
    ],
    3: [  # Legs — Quads & Glutes
        (1, "Goblet Squat",   "squat",        "quads",     3, "12-15", 90),
        (2, "Leg Press",      "leg_press",    "quads",     4, "10-15", 120),
        (3, "Romanian Deadlift","hinge",      "hamstrings",4, "8-10",  120),
        (4, "Leg Curl",       "leg_curl",     "hamstrings",3, "10-15", 60),
        (5, "Hip Thrust",     "hip_thrust",   "glutes",    4, "10-15", 90),
        (6, "Calf Raise",     "calf_raise",   "calves",    4, "15-20", 60),
    ],
    4: [  # Push — Shoulders & Arms
        (1, "Overhead Press",           "vertical_press", "shoulders", 4, "6-10",  120),
        (2, "Lateral Raise",            "lateral_raise",  "side_delt", 3, "12-20", 60),
        (3, "Incline Dumbbell Press",   "incline_press",  "upper_chest",3,"10-12", 90),
        (4, "Tricep Pushdown",          "pushdown",       "triceps",   3, "10-15", 60),
        (5, "Barbell Curl",             "curl",           "biceps",    3, "8-12",  60),
    ],
    5: [  # Pull — Back, Rear Delt & Hamstrings
        (1, "Pull-up",          "vertical_pull",   "back",      4, "6-10",  120),
        (2, "Barbell Row",      "horizontal_pull", "back",      3, "8-10",  120),
        (3, "Face Pull",        "face_pull",       "rear_delt", 3, "15-20", 60),
        (4, "Romanian Deadlift","hinge",           "hamstrings",3, "8-10",  120),
        (5, "Leg Curl",         "leg_curl",        "hamstrings",3, "10-15", 60),
        (6, "Hammer Curl",      "curl",            "biceps",    3, "10-12", 60),
    ],
}

for day_num, exercises in TEMPLATE_EXERCISES.items():
    day_id = day_ids.get(day_num)
    if not day_id:
        print(f"  ✗ missing day_id for day {day_num}, skipping")
        continue
    for (slot, name, pattern, muscle, sets, reps, rest) in exercises:
        sql(
            f"""
            INSERT INTO workout_template_exercises
              (template_day_id, slot, exercise_id, movement_pattern, target_muscle, sets, reps, rest_seconds)
            VALUES (
              '{day_id}', {slot}, {ex_id(name)}, '{pattern}', '{muscle}', {sets}, '{reps}', {rest}
            )
            ON CONFLICT DO NOTHING
            """,
            f"  day{day_num} slot{slot}: {name}",
        )

# ── 6. Summary ───────────────────────────────────────────────────────────────
print("\n=== Done ===")
counts = sql("""
    SELECT
      (SELECT count(*) FROM exercises)               AS exercises,
      (SELECT count(*) FROM workout_templates)        AS templates,
      (SELECT count(*) FROM workout_template_days)    AS days,
      (SELECT count(*) FROM workout_template_exercises) AS exercises_in_templates
""", "row counts")
if counts:
    c = counts[0]
    print(f"""
  exercises             : {c['exercises']}
  workout_templates     : {c['templates']}
  workout_template_days : {c['days']}
  template_exercises    : {c['exercises_in_templates']}

  ✅ Ready. Ask FitAgent for a workout plan!
""")
