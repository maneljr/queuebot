-- Queuebot: esquema inicial sem credenciais ou dados de usuario.

-- Aplicar somente apos conferir tabelas existentes no projeto autorizado.

BEGIN;

SET LOCAL search_path TO public, pg_catalog;

CREATE TABLE IF NOT EXISTS qb_rate_limits (
	id VARCHAR(96) NOT NULL, 
	hits INTEGER NOT NULL, 
	expires_at FLOAT NOT NULL, 
	PRIMARY KEY (id)
);

ALTER TABLE public.qb_rate_limits ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.qb_rate_limits FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_users (
	id VARCHAR(36) NOT NULL, 
	name VARCHAR(80) NOT NULL, 
	invite_hash VARCHAR(64) NOT NULL, 
	is_admin BOOLEAN NOT NULL, 
	disabled BOOLEAN NOT NULL, 
	created_at FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (invite_hash)
);

ALTER TABLE public.qb_users ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.qb_users FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_worker (
	id SERIAL NOT NULL, 
	seen_at FLOAT NOT NULL, 
	PRIMARY KEY (id)
);

ALTER TABLE public.qb_worker ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.qb_worker FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_accounts (
	user_id VARCHAR(36) NOT NULL, 
	session_cipher TEXT, 
	state_cipher TEXT, 
	PRIMARY KEY (user_id), 
	FOREIGN KEY(user_id) REFERENCES qb_users (id)
);

ALTER TABLE public.qb_accounts ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.qb_accounts FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_commands (
	id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	kind VARCHAR(24) NOT NULL, 
	payload_cipher TEXT, 
	result_cipher TEXT, 
	status VARCHAR(16) NOT NULL, 
	error TEXT, 
	created_at FLOAT NOT NULL, 
	expires_at FLOAT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES qb_users (id)
);

CREATE INDEX IF NOT EXISTS ix_qb_commands_status ON qb_commands (status);

CREATE INDEX IF NOT EXISTS ix_qb_commands_user_id ON qb_commands (user_id);

ALTER TABLE public.qb_commands ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.qb_commands FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_rounds (
	id VARCHAR(36) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	group_id BIGINT NOT NULL, 
	group_name TEXT NOT NULL, 
	message TEXT NOT NULL, 
	send BOOLEAN NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	created_at FLOAT NOT NULL, 
	expires_at FLOAT NOT NULL, 
	event_at VARCHAR(40), 
	check_ms FLOAT, 
	event_to_send_ms FLOAT, 
	send_to_ack_ms FLOAT, 
	message_id BIGINT, 
	permission_source VARCHAR(32), 
	error TEXT, 
	PRIMARY KEY (id), 
	FOREIGN KEY(user_id) REFERENCES qb_users (id)
);

CREATE INDEX IF NOT EXISTS ix_qb_rounds_user_id ON qb_rounds (user_id);

ALTER TABLE public.qb_rounds ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.qb_rounds FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_tokens (
	token_hash VARCHAR(64) NOT NULL, 
	user_id VARCHAR(36) NOT NULL, 
	expires_at FLOAT NOT NULL, 
	PRIMARY KEY (token_hash), 
	FOREIGN KEY(user_id) REFERENCES qb_users (id)
);

ALTER TABLE public.qb_tokens ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.qb_tokens FROM anon, authenticated;

CREATE INDEX IF NOT EXISTS ix_qb_tokens_expiry ON public.qb_tokens (expires_at);

CREATE INDEX IF NOT EXISTS ix_qb_commands_expiry ON public.qb_commands (expires_at);

CREATE INDEX IF NOT EXISTS ix_qb_rate_limits_expiry ON public.qb_rate_limits (expires_at);

CREATE INDEX IF NOT EXISTS ix_qb_rounds_user_created ON public.qb_rounds (user_id, created_at DESC);

COMMIT;
