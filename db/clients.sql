-- Full M4 schema (M2 base + M4 scheduling columns).
-- If upgrading from M2, run the ALTER TABLE block at the bottom.

create table if not exists clients (
    chat_id                      text        primary key,
    subscription_status          text        not null default 'trial',
    trial_ends_at                timestamptz,
    paid_until                   timestamptz,
    is_paid                      boolean     not null default false,
    stage                        text        not null default 'new',
    profile                      jsonb,
    onboarding_state             jsonb,
    last_user_message_at         timestamptz,
    last_checkin_sent_at         timestamptz,
    last_weekly_summary_sent_at  timestamptz,
    last_reengagement_sent_at    timestamptz,
    created_at                   timestamptz not null default now()
);

-- For existing M2 installs, run:
-- alter table clients add column if not exists last_user_message_at        timestamptz;
-- alter table clients add column if not exists last_checkin_sent_at        timestamptz;
-- alter table clients add column if not exists last_weekly_summary_sent_at timestamptz;
-- alter table clients add column if not exists last_reengagement_sent_at   timestamptz;
