-- Additive: existing rounds, sessions and balances are preserved.
BEGIN;
CREATE TABLE IF NOT EXISTS qb_round_schedules (
  round_id VARCHAR(36) PRIMARY KEY REFERENCES qb_rounds(id),
  scheduled_for FLOAT NOT NULL,
  attempt_count INTEGER DEFAULT 0 NOT NULL,
  refusal_count INTEGER DEFAULT 0 NOT NULL,
  error_type VARCHAR(64)
);
ALTER TABLE public.qb_round_schedules ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_round_schedules FROM anon, authenticated;
CREATE TABLE IF NOT EXISTS qb_telegram_holds (
  telegram_id BIGINT PRIMARY KEY,
  until_at FLOAT NOT NULL,
  manual_review BOOLEAN DEFAULT false NOT NULL,
  error_type VARCHAR(64) NOT NULL
);
ALTER TABLE public.qb_telegram_holds ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_telegram_holds FROM anon, authenticated;
COMMIT;
