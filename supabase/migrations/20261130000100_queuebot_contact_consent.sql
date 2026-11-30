-- Optional verified-phone retention for future offers; no existing customers are opted in.
BEGIN;

CREATE TABLE IF NOT EXISTS qb_contact_consent_events (
	id VARCHAR(36) NOT NULL,
	user_id VARCHAR(36) NOT NULL,
	consent BOOLEAN NOT NULL,
	occurred_at FLOAT NOT NULL,
	consent_version VARCHAR(32) NOT NULL,
	consent_text TEXT NOT NULL,
	source VARCHAR(16) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id) REFERENCES qb_customers (user_id)
);

ALTER TABLE public.qb_contact_consent_events ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_contact_consent_events FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_contact_preferences (
	user_id VARCHAR(36) NOT NULL,
	consent BOOLEAN DEFAULT false NOT NULL,
	phone_cipher TEXT,
	updated_at FLOAT NOT NULL,
	granted_at FLOAT,
	withdrawn_at FLOAT,
	consent_version VARCHAR(32) NOT NULL,
	consent_text TEXT NOT NULL,
	PRIMARY KEY (user_id),
	CONSTRAINT qb_contact_phone_requires_consent CHECK (consent OR phone_cipher IS NULL),
	FOREIGN KEY(user_id) REFERENCES qb_customers (user_id)
);

ALTER TABLE public.qb_contact_preferences ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_contact_preferences FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_login_contact_choices (
	attempt_id VARCHAR(36) NOT NULL,
	consent BOOLEAN NOT NULL,
	chosen_at FLOAT NOT NULL,
	consent_version VARCHAR(32) NOT NULL,
	consent_text TEXT NOT NULL,
	PRIMARY KEY (attempt_id),
	FOREIGN KEY(attempt_id) REFERENCES qb_login_attempts (id) ON DELETE CASCADE
);

ALTER TABLE public.qb_login_contact_choices ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_login_contact_choices FROM anon, authenticated;

CREATE INDEX IF NOT EXISTS ix_qb_contact_events_user_time ON public.qb_contact_consent_events (user_id, occurred_at DESC);

COMMIT;
