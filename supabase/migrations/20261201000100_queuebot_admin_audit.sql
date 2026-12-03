-- Audited administrative operations; no role changes or data backfill.
BEGIN;

CREATE TABLE IF NOT EXISTS qb_admin_audit (
	id VARCHAR(36) NOT NULL,
	actor_id VARCHAR(36) NOT NULL,
	target_id VARCHAR(36) NOT NULL,
	action VARCHAR(32) NOT NULL,
	reference VARCHAR(160) NOT NULL,
	details TEXT NOT NULL,
	created_at FLOAT NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(actor_id) REFERENCES qb_users (id),
	FOREIGN KEY(target_id) REFERENCES qb_users (id),
	UNIQUE (reference)
);

ALTER TABLE public.qb_admin_audit ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_admin_audit FROM anon, authenticated;
CREATE INDEX IF NOT EXISTS ix_qb_admin_audit_created ON public.qb_admin_audit (created_at DESC);

CREATE INDEX IF NOT EXISTS ix_qb_admin_audit_target_created ON public.qb_admin_audit (target_id, created_at DESC);

COMMIT;
