BEGIN;
CREATE TABLE IF NOT EXISTS qb_round_feedback (
    round_id VARCHAR(36) PRIMARY KEY REFERENCES public.qb_rounds(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    group_size INTEGER,
    CHECK (position > 0 AND (group_size IS NULL OR group_size >= position))
);
ALTER TABLE public.qb_round_feedback ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_round_feedback FROM anon, authenticated;
COMMIT;
