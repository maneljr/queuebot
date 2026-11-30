-- Public signup through verified Telegram sessions and prepaid participation credits.
BEGIN;

CREATE TABLE IF NOT EXISTS qb_customers (
	user_id VARCHAR(36) NOT NULL,
	telegram_id BIGINT NOT NULL,
	username VARCHAR(80),
	credits_available INTEGER DEFAULT '0' NOT NULL,
	credits_reserved INTEGER DEFAULT '0' NOT NULL,
	PRIMARY KEY (user_id),
	CONSTRAINT qb_credits_available_nonnegative CHECK (credits_available >= 0),
	CONSTRAINT qb_credits_reserved_nonnegative CHECK (credits_reserved >= 0),
	FOREIGN KEY(user_id) REFERENCES qb_users (id),
	UNIQUE (telegram_id)
);

ALTER TABLE public.qb_customers ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_customers FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_login_attempts (
	id VARCHAR(36) NOT NULL,
	token_hash VARCHAR(64) NOT NULL,
	created_at FLOAT NOT NULL,
	expires_at FLOAT NOT NULL,
	kind VARCHAR(24),
	payload_cipher TEXT,
	command_status VARCHAR(16) NOT NULL,
	state_cipher TEXT,
	user_id VARCHAR(36),
	access_cipher TEXT,
	PRIMARY KEY (id),
	UNIQUE (token_hash),
	FOREIGN KEY(user_id) REFERENCES qb_users (id)
);

ALTER TABLE public.qb_login_attempts ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_login_attempts FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_credit_events (
	id VARCHAR(36) NOT NULL,
	user_id VARCHAR(36) NOT NULL,
	round_id VARCHAR(36),
	kind VARCHAR(24) NOT NULL,
	available_delta INTEGER NOT NULL,
	reserved_delta INTEGER NOT NULL,
	reference VARCHAR(160) NOT NULL,
	created_at FLOAT NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(user_id) REFERENCES qb_customers (user_id),
	FOREIGN KEY(round_id) REFERENCES qb_rounds (id),
	UNIQUE (reference)
);

ALTER TABLE public.qb_credit_events ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_credit_events FROM anon, authenticated;

CREATE TABLE IF NOT EXISTS qb_credit_reservations (
	round_id VARCHAR(36) NOT NULL,
	user_id VARCHAR(36) NOT NULL,
	status VARCHAR(16) NOT NULL,
	PRIMARY KEY (round_id),
	CONSTRAINT qb_credit_reservation_status CHECK (status IN ('reserved','review','consumed','released')),
	FOREIGN KEY(round_id) REFERENCES qb_rounds (id),
	FOREIGN KEY(user_id) REFERENCES qb_customers (user_id)
);

ALTER TABLE public.qb_credit_reservations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.qb_credit_reservations FROM anon, authenticated;

CREATE INDEX IF NOT EXISTS ix_qb_login_attempts_expiry ON public.qb_login_attempts (expires_at);
CREATE INDEX IF NOT EXISTS ix_qb_credit_events_user_created ON public.qb_credit_events (user_id, created_at DESC);

-- Manual top-up: the reference identifies one payment and makes repeated execution safe.
CREATE OR REPLACE FUNCTION public.qb_grant_credits(p_customer_id text, p_amount integer, p_reference text)
RETURNS integer LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE previous public.qb_credit_events%ROWTYPE; balance integer;
BEGIN
  IF p_amount IS NULL OR p_amount <= 0 OR p_reference IS NULL OR length(trim(p_reference)) = 0 OR length(p_reference) > 160 THEN
    RAISE EXCEPTION 'Informe uma quantidade positiva e uma referencia unica de ate 160 caracteres';
  END IF;
  SELECT credits_available INTO balance FROM public.qb_customers WHERE user_id = p_customer_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'Cliente nao encontrado'; END IF;
  SELECT * INTO previous FROM public.qb_credit_events WHERE reference = p_reference;
  IF FOUND THEN
    IF previous.user_id <> p_customer_id OR previous.kind <> 'grant' OR previous.available_delta <> p_amount THEN
      RAISE EXCEPTION 'Referencia ja utilizada para outra operacao';
    END IF;
    RETURN balance;
  END IF;
  UPDATE public.qb_customers SET credits_available = credits_available + p_amount
    WHERE user_id = p_customer_id RETURNING credits_available INTO balance;
  INSERT INTO public.qb_credit_events (id,user_id,kind,available_delta,reserved_delta,reference,created_at)
    VALUES (gen_random_uuid()::text,p_customer_id,'grant',p_amount,0,p_reference,extract(epoch FROM now()));
  RETURN balance;
END;
$$;
REVOKE ALL ON FUNCTION public.qb_grant_credits(text,integer,text) FROM PUBLIC, anon, authenticated;

-- Resolve only an uncertain/interrupted result after checking the actual Telegram history.
CREATE OR REPLACE FUNCTION public.qb_resolve_credit(p_round_id text, p_sent boolean)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER SET search_path = '' AS $$
DECLARE reservation public.qb_credit_reservations%ROWTYPE; outcome text; change integer;
BEGIN
  IF p_sent IS NULL THEN RAISE EXCEPTION 'Informe se o envio foi confirmado'; END IF;
  SELECT * INTO reservation FROM public.qb_credit_reservations WHERE round_id = p_round_id FOR UPDATE;
  IF NOT FOUND THEN RAISE EXCEPTION 'Reserva nao encontrada'; END IF;
  outcome := CASE WHEN p_sent THEN 'consumed' ELSE 'released' END;
  IF reservation.status = outcome THEN RETURN outcome; END IF;
  IF reservation.status <> 'review' THEN RAISE EXCEPTION 'A reserva nao esta em conferencia'; END IF;
  change := CASE WHEN p_sent THEN 0 ELSE 1 END;
  UPDATE public.qb_credit_reservations SET status = outcome WHERE round_id = p_round_id;
  UPDATE public.qb_customers SET credits_available = credits_available + change,
    credits_reserved = credits_reserved - 1 WHERE user_id = reservation.user_id;
  INSERT INTO public.qb_credit_events (id,user_id,round_id,kind,available_delta,reserved_delta,reference,created_at)
    VALUES (gen_random_uuid()::text,reservation.user_id,p_round_id,outcome,change,-1,
      outcome || ':' || p_round_id,extract(epoch FROM now()));
  RETURN outcome;
END;
$$;
REVOKE ALL ON FUNCTION public.qb_resolve_credit(text,boolean) FROM PUBLIC, anon, authenticated;

COMMIT;
