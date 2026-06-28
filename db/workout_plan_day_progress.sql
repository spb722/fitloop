-- workout_plan_day_progress.sql
--
-- Adds day-progress tracking to user_workout_plans so the Training agent can
-- answer "what is my workout for today?".
--
-- current_day is the 1-based pointer into plan_json.days that the user is
-- currently on. It defaults to 1 (day one of the split) and advances by one
-- each time a workout is logged (cycling back to 1 after the last day).
--
-- This is the source of truth the get_todays_workout tool reads; the LLM never
-- computes it — the tool does.

ALTER TABLE user_workout_plans
  ADD COLUMN IF NOT EXISTS current_day int NOT NULL DEFAULT 1;
