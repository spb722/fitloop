-- workout_repository.sql
-- FitAgent workout repository schema
-- Run against Supabase (PostgreSQL) to set up workout plan tables.

-- 1. exercises
CREATE TABLE IF NOT EXISTS exercises (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name                text NOT NULL,
  primary_muscle      text NOT NULL,
  secondary_muscles   text[] DEFAULT '{}',
  movement_pattern    text,
  equipment           text[] DEFAULT '{}',
  level               text,
  joint_stress        jsonb DEFAULT '{}',
  contraindications   text[] DEFAULT '{}',
  substitutions       text[] DEFAULT '{}',
  default_sets        int,
  default_reps        text,
  notes               text,
  created_at          timestamptz DEFAULT now()
);

-- 2. workout_templates
CREATE TABLE IF NOT EXISTS workout_templates (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  template_name        text NOT NULL,
  goal                 text NOT NULL,
  level                text NOT NULL,
  days_per_week        int NOT NULL,
  equipment_required   text[] DEFAULT '{}',
  split_type           text,
  target_muscles       text[] DEFAULT '{}',
  contraindications    text[] DEFAULT '{}',
  mentor_name          text,
  source_document      text,
  description          text,
  created_at           timestamptz DEFAULT now()
);

-- 3. workout_template_days
CREATE TABLE IF NOT EXISTS workout_template_days (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  template_id  uuid REFERENCES workout_templates(id) ON DELETE CASCADE,
  day_number   int NOT NULL,
  focus        text NOT NULL,
  notes        text
);

-- 4. workout_template_exercises
CREATE TABLE IF NOT EXISTS workout_template_exercises (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  template_day_id  uuid REFERENCES workout_template_days(id) ON DELETE CASCADE,
  slot             int NOT NULL,
  exercise_id      uuid REFERENCES exercises(id),    -- nullable: slot may be movement-pattern only
  movement_pattern text,
  target_muscle    text,
  sets             int,
  reps             text,
  rest_seconds     int,
  notes            text
);

-- 5. user_workout_plans
CREATE TABLE IF NOT EXISTS user_workout_plans (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  chat_id          text NOT NULL,
  template_id      uuid REFERENCES workout_templates(id),
  status           text NOT NULL DEFAULT 'active',
  assigned_at      timestamptz DEFAULT now(),
  profile_snapshot jsonb NOT NULL,
  selection_reason text,
  modifications    jsonb DEFAULT '[]',
  plan_json        jsonb NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_workout_plans_chat_id ON user_workout_plans(chat_id);
CREATE INDEX IF NOT EXISTS idx_workout_templates_goal_level ON workout_templates(goal, level);

/*
=============================================================================
SEED EXAMPLES  —  commented out, for developer reference only
These illustrate the expected data shape for each table.
=============================================================================

-- exercises example
INSERT INTO exercises (
  name, primary_muscle, secondary_muscles, movement_pattern,
  equipment, level, joint_stress, contraindications,
  substitutions, default_sets, default_reps, notes
) VALUES (
  'Barbell Back Squat',
  'quadriceps',
  ARRAY['glutes', 'hamstrings', 'core'],
  'squat',
  ARRAY['barbell', 'rack'],
  'intermediate',
  '{"knee": "high", "lower_back": "moderate"}',
  ARRAY['knee_pain', 'lower_back_injury'],
  ARRAY['goblet squat', 'leg press', 'hack squat'],
  4,
  '6-10',
  'Keep chest up and knees tracking over toes.'
);

-- workout_templates example
INSERT INTO workout_templates (
  template_name, goal, level, days_per_week,
  equipment_required, split_type, target_muscles,
  contraindications, mentor_name, source_document, description
) VALUES (
  'PPL Hypertrophy 4-Day',
  'muscle_gain',
  'intermediate',
  4,
  ARRAY['barbell', 'dumbbells', 'cables', 'rack'],
  'push_pull_legs',
  ARRAY['chest', 'back', 'shoulders', 'quadriceps', 'hamstrings'],
  ARRAY['shoulder_impingement'],
  'Jeff Nippard',
  'Science-Based PPL Program v2',
  'Four-day push/pull/legs split optimised for hypertrophy with progressive overload.'
);

-- workout_template_days example  (template_id must reference an existing workout_templates row)
INSERT INTO workout_template_days (
  template_id, day_number, focus, notes
) VALUES (
  'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx',
  1,
  'Push – Chest, Shoulders, Triceps',
  'Start with compound movements; finish with isolation.'
);

-- workout_template_exercises example  (template_day_id and exercise_id must reference existing rows)
INSERT INTO workout_template_exercises (
  template_day_id, slot, exercise_id, movement_pattern,
  target_muscle, sets, reps, rest_seconds, notes
) VALUES (
  'yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy',
  1,
  'zzzzzzzz-zzzz-zzzz-zzzz-zzzzzzzzzzzz',
  'horizontal_push',
  'chest',
  4,
  '6-10',
  120,
  'Focus on full range of motion and controlled eccentric.'
);

-- user_workout_plans example  (template_id must reference an existing workout_templates row)
INSERT INTO user_workout_plans (
  chat_id, template_id, status, profile_snapshot,
  selection_reason, modifications, plan_json
) VALUES (
  '123456789',
  'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx',
  'active',
  '{"goal": "muscle_gain", "level": "intermediate", "days_available": 4, "equipment": ["barbell", "dumbbells"]}',
  'Matched goal=muscle_gain, level=intermediate, days_per_week=4; no contraindication conflicts.',
  '[]',
  '{
    "weeks": 8,
    "days": [
      {
        "day_number": 1,
        "focus": "Push",
        "exercises": [
          {"slot": 1, "name": "Barbell Back Squat", "sets": 4, "reps": "6-10", "rest_seconds": 120}
        ]
      }
    ]
  }'
);

=============================================================================
END SEED EXAMPLES
=============================================================================
*/
