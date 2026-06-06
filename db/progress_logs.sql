-- progress_logs.sql
-- Meal rows live here (log_type = 'meal'). The same table will later hold
-- weight, workout, and measurement logs — that's why `value` is JSONB.
--
-- Identity is the Telegram chat_id (text). No auth, per the personal build:
-- the user is whoever is messaging from their Telegram chat.

create table if not exists progress_logs (
    log_id      uuid        primary key default gen_random_uuid(),
    chat_id     text        not null,
    log_type    text        not null,          -- 'meal' | 'weight' | 'workout' | ...
    value       jsonb       not null,          -- see shape below
    logged_at   timestamptz not null default now()
);

-- Fast lookup of "today's meals for this user" (the update / running-total context).
create index if not exists progress_logs_chat_time_idx
    on progress_logs (chat_id, logged_at desc);

-- Shape of `value` for a meal row:
-- {
--   "foods": [
--     { "name": "roti", "quantity": "2 pieces",
--       "calories": 240, "protein_g": 6, "carbs_g": 46, "fat_g": 3 },
--     { "name": "dal",  "quantity": "1 bowl",
--       "calories": 180, "protein_g": 12, "carbs_g": 22, "fat_g": 4 }
--   ],
--   "totals":     { "calories": 420, "protein_g": 18, "carbs_g": 68, "fat_g": 7 },
--   "confidence": "high" | "medium" | "low",
--   "meal_label": "lunch" | null
-- }
