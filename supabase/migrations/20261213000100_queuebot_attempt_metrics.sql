BEGIN;
CREATE TABLE IF NOT EXISTS qb_attempt_metrics (
    round_id VARCHAR(36) PRIMARY KEY REFERENCES qb_round_schedules(round_id) ON DELETE CASCADE,
    trace TEXT NOT NULL
);
ALTER TABLE public.qb_attempt_metrics ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_attempt_metrics FROM anon, authenticated;
COMMIT;
