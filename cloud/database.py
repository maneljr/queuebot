import hashlib
import json
import secrets
import time
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import (BigInteger, Boolean, Column, Float, ForeignKey, Integer,
                        MetaData, String, Table, Text, CheckConstraint, create_engine, delete,
                        func, insert, select, text, update)
from sqlalchemy.pool import StaticPool
from .contact import CONSENT_TEXT, CONSENT_VERSION, verified_phone

metadata = MetaData()
users = Table('qb_users', metadata,
    Column('id', String(36), primary_key=True), Column('name', String(80), nullable=False),
    Column('invite_hash', String(64), unique=True, nullable=False),
    Column('is_admin', Boolean, nullable=False, default=False),
    Column('disabled', Boolean, nullable=False, default=False), Column('created_at', Float, nullable=False))
tokens = Table('qb_tokens', metadata,
    Column('token_hash', String(64), primary_key=True),
    Column('user_id', String(36), ForeignKey('qb_users.id'), nullable=False),
    Column('expires_at', Float, nullable=False))
accounts = Table('qb_accounts', metadata,
    Column('user_id', String(36), ForeignKey('qb_users.id'), primary_key=True),
    Column('session_cipher', Text), Column('state_cipher', Text))
commands = Table('qb_commands', metadata,
    Column('id', String(36), primary_key=True),
    Column('user_id', String(36), ForeignKey('qb_users.id'), nullable=False, index=True),
    Column('kind', String(24), nullable=False), Column('payload_cipher', Text),
    Column('result_cipher', Text), Column('status', String(16), nullable=False, index=True),
    Column('error', Text), Column('created_at', Float, nullable=False),
    Column('expires_at', Float, nullable=False))
rounds = Table('qb_rounds', metadata,
    Column('id', String(36), primary_key=True),
    Column('user_id', String(36), ForeignKey('qb_users.id'), nullable=False, index=True),
    Column('group_id', BigInteger, nullable=False), Column('group_name', Text, nullable=False),
    Column('message', Text, nullable=False), Column('send', Boolean, nullable=False),
    Column('status', String(32), nullable=False), Column('created_at', Float, nullable=False),
    Column('expires_at', Float, nullable=False), Column('event_at', String(40)),
    Column('check_ms', Float), Column('event_to_send_ms', Float),
    Column('send_to_ack_ms', Float), Column('message_id', BigInteger),
    Column('permission_source', String(32)), Column('error', Text))
round_feedback = Table('qb_round_feedback', metadata,
    Column('round_id', String(36), ForeignKey('qb_rounds.id', ondelete='CASCADE'), primary_key=True),
    Column('position', Integer, nullable=False),
    Column('group_size', Integer),
    CheckConstraint('position > 0 AND (group_size IS NULL OR group_size >= position)'))
heartbeat = Table('qb_worker', metadata,
    Column('id', Integer, primary_key=True), Column('seen_at', Float, nullable=False))
limits = Table('qb_rate_limits', metadata,
    Column('id', String(96), primary_key=True), Column('hits', Integer, nullable=False),
    Column('expires_at', Float, nullable=False))
# Separate tables preserve existing users and sessions without rewriting their schema.
customers = Table('qb_customers', metadata,
    Column('user_id', String(36), ForeignKey('qb_users.id'), primary_key=True),
    Column('telegram_id', BigInteger, unique=True, nullable=False),
    Column('username', String(80)),
    Column('credits_available', Integer, nullable=False, server_default='0'),
    Column('credits_reserved', Integer, nullable=False, server_default='0'),
    CheckConstraint('credits_available >= 0', name='qb_credits_available_nonnegative'),
    CheckConstraint('credits_reserved >= 0', name='qb_credits_reserved_nonnegative'))
credit_reservations = Table('qb_credit_reservations', metadata,
    Column('round_id', String(36), ForeignKey('qb_rounds.id'), primary_key=True),
    Column('user_id', String(36), ForeignKey('qb_customers.user_id'), nullable=False),
    Column('status', String(16), nullable=False),
    CheckConstraint("status IN ('reserved','review','consumed','released')", name='qb_credit_reservation_status'))
credit_events = Table('qb_credit_events', metadata,
    Column('id', String(36), primary_key=True),
    Column('user_id', String(36), ForeignKey('qb_customers.user_id'), nullable=False),
    Column('round_id', String(36), ForeignKey('qb_rounds.id')),
    Column('kind', String(24), nullable=False),
    Column('available_delta', Integer, nullable=False),
    Column('reserved_delta', Integer, nullable=False),
    Column('reference', String(160), unique=True, nullable=False),
    Column('created_at', Float, nullable=False))
login_attempts = Table('qb_login_attempts', metadata,
    Column('id', String(36), primary_key=True),
    Column('token_hash', String(64), unique=True, nullable=False),
    Column('created_at', Float, nullable=False), Column('expires_at', Float, nullable=False),
    Column('kind', String(24)), Column('payload_cipher', Text),
    Column('command_status', String(16), nullable=False), Column('state_cipher', Text),
    Column('user_id', String(36), ForeignKey('qb_users.id')), Column('access_cipher', Text))
contact_preferences = Table('qb_contact_preferences', metadata,
    Column('user_id', String(36), ForeignKey('qb_customers.user_id'), primary_key=True),
    Column('consent', Boolean, nullable=False, server_default=text('false')),
    Column('phone_cipher', Text), Column('updated_at', Float, nullable=False),
    Column('granted_at', Float), Column('withdrawn_at', Float),
    Column('consent_version', String(32), nullable=False), Column('consent_text', Text, nullable=False),
    CheckConstraint('consent OR phone_cipher IS NULL', name='qb_contact_phone_requires_consent'))
contact_events = Table('qb_contact_consent_events', metadata,
    Column('id', String(36), primary_key=True),
    Column('user_id', String(36), ForeignKey('qb_customers.user_id'), nullable=False),
    Column('consent', Boolean, nullable=False), Column('occurred_at', Float, nullable=False),
    Column('consent_version', String(32), nullable=False), Column('consent_text', Text, nullable=False),
    Column('source', String(16), nullable=False))
login_contact_choices = Table('qb_login_contact_choices', metadata,
    Column('attempt_id', String(36), ForeignKey('qb_login_attempts.id', ondelete='CASCADE'), primary_key=True),
    Column('consent', Boolean, nullable=False), Column('chosen_at', Float, nullable=False),
    Column('consent_version', String(32), nullable=False), Column('consent_text', Text, nullable=False))
admin_audit = Table('qb_admin_audit', metadata,
    Column('id', String(36), primary_key=True),
    Column('actor_id', String(36), ForeignKey('qb_users.id'), nullable=False),
    Column('target_id', String(36), ForeignKey('qb_users.id'), nullable=False),
    Column('action', String(32), nullable=False), Column('reference', String(160), unique=True, nullable=False),
    Column('details', Text, nullable=False), Column('created_at', Float, nullable=False))
round_schedules = Table('qb_round_schedules', metadata,
    Column('round_id', String(36), ForeignKey('qb_rounds.id'), primary_key=True),
    Column('scheduled_for', Float, nullable=False),
    Column('attempt_count', Integer, nullable=False, server_default='0'),
    Column('refusal_count', Integer, nullable=False, server_default='0'),
    Column('error_type', String(64)))
attempt_metrics = Table('qb_attempt_metrics', metadata,
    Column('round_id', String(36), ForeignKey('qb_round_schedules.round_id', ondelete='CASCADE'), primary_key=True),
    Column('trace', Text, nullable=False))
telegram_holds = Table('qb_telegram_holds', metadata,
    Column('telegram_id', BigInteger, primary_key=True),
    Column('until_at', Float, nullable=False),
    Column('manual_review', Boolean, nullable=False, server_default=text('false')),
    Column('error_type', String(64), nullable=False))
ACTIVE = ('reserved', 'waiting_open', 'waiting_block', 'waiting_schedule')


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Database:
    def __init__(self, url, key, *, signup_credits=15):
        if type(signup_credits) is not int or not 0 <= signup_credits <= 10000:
            raise ValueError('SIGNUP_TRIAL_CREDITS deve estar entre 0 e 10000.')
        self.signup_credits = signup_credits
        if url.startswith('postgres://'):
            url = 'postgresql+psycopg://' + url[len('postgres://'):]
        elif url.startswith('postgresql://'):
            url = 'postgresql+psycopg://' + url[len('postgresql://'):]
        options = {'pool_pre_ping': True}
        if url.startswith('sqlite'):
            options['connect_args'] = {'check_same_thread': False}
            if url.endswith(':memory:'):
                options['poolclass'] = StaticPool
        else:
            # Compativel com Supavisor em modo transacional, sem prepared statements.
            options['connect_args'] = {'prepare_threshold': None, 'connect_timeout': 10}
            options.update(pool_size=3, max_overflow=2, pool_recycle=300)
        self.engine = create_engine(url, **options)
        self.fernet = Fernet(key.encode())

    def seal(self, value):
        return self.fernet.encrypt(json.dumps(value, ensure_ascii=False).encode()).decode()

    def unseal(self, value):
        return json.loads(self.fernet.decrypt(value.encode())) if value else None

    def initialize(self):
        # DDL e protecao na mesma transacao: nenhuma tabela fica exposta entre passos.
        with self.engine.begin() as connection:
            metadata.create_all(connection)
            if self.engine.dialect.name == 'postgresql':
                for table in metadata.sorted_tables:
                    # Acesso via backend/role proprietaria. Sem policies para anon/authenticated.
                    connection.execute(text(f'ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY'))
                    for role in ('anon', 'authenticated'):
                        if connection.scalar(text('SELECT 1 FROM pg_roles WHERE rolname=:role'), {'role': role}):
                            connection.execute(text(f'REVOKE ALL ON TABLE {table.name} FROM {role}'))

    def bootstrap(self, code):
        if not code:
            return
        if len(code) < 24:
            raise ValueError('BOOTSTRAP_INVITE_CODE deve ter pelo menos 24 caracteres aleatorios.')
        with self.engine.begin() as connection:
            if connection.scalar(select(func.count()).select_from(users).where(users.c.is_admin)):
                return
            connection.execute(insert(users).values(id=str(uuid.uuid4()), name='Administrador',
                invite_hash=digest(code), is_admin=True, disabled=False, created_at=time.time()))

    def invite(self, name):
        code, user_id = secrets.token_urlsafe(32), str(uuid.uuid4())
        with self.engine.begin() as connection:
            connection.execute(insert(users).values(id=user_id, name=name, invite_hash=digest(code),
                is_admin=False, disabled=False, created_at=time.time()))
        return {'id': user_id, 'name': name, 'code': code}

    def list_users(self):
        with self.engine.connect() as c:
            return [dict(row) for row in c.execute(select(users.c.id, users.c.name,
                users.c.is_admin, users.c.disabled, customers.c.telegram_id, customers.c.username,
                customers.c.credits_available, customers.c.credits_reserved).select_from(
                    users.outerjoin(customers, users.c.id == customers.c.user_id)).order_by(users.c.created_at)).mappings()]

    def user(self, user_id):
        with self.engine.connect() as c:
            row = c.execute(select(users).where(users.c.id == user_id)).mappings().first()
            if not row:
                return None
            result = dict(row)
            result['admin_block_id'] = c.scalar(select(admin_audit.c.id).where(admin_audit.c.target_id == user_id,
                admin_audit.c.action == 'access', admin_audit.c.details.contains('"blocked": true')).order_by(admin_audit.c.created_at.desc(), admin_audit.c.id.desc()).limit(1))
            return result

    def access(self, code):
        with self.engine.begin() as c:
            row = c.execute(select(users).where(users.c.invite_hash == digest(code),
                                                users.c.disabled.is_(False))).mappings().first()
            if not row:
                return None
            token = secrets.token_urlsafe(32)
            c.execute(insert(tokens).values(token_hash=digest(token), user_id=row['id'],
                                            expires_at=time.time() + 7 * 86400))
            return token

    def authenticate(self, token):
        if not token:
            return None
        with self.engine.connect() as c:
            row = c.execute(select(users).join(tokens, tokens.c.user_id == users.c.id).where(
                tokens.c.token_hash == digest(token), tokens.c.expires_at > time.time(),
                users.c.disabled.is_(False))).mappings().first()
            return dict(row) if row else None

    def logout(self, token):
        with self.engine.begin() as c:
            c.execute(delete(tokens).where(tokens.c.token_hash == digest(token)))

    def revoke(self, user_id):
        with self.engine.begin() as c:
            c.execute(update(users).where(users.c.id == user_id).values(disabled=True))
            c.execute(delete(tokens).where(tokens.c.user_id == user_id))
            c.execute(update(commands).where(commands.c.user_id == user_id,
                commands.c.status == 'pending').values(status='failed', payload_cipher=None,
                                                       error='Acesso revogado.'))

    def account(self, user_id):
        with self.engine.connect() as c:
            row = c.execute(select(accounts).where(accounts.c.user_id == user_id)).mappings().first()
        return dict(row) if row else {'session_cipher': None, 'state_cipher': None}

    def save_account(self, user_id, *, state, session=None, clear_session=False):
        values = {'state_cipher': self.seal(state)}
        if session is not None or clear_session:
            values['session_cipher'] = self.seal(session) if session else None
        with self.engine.begin() as c:
            if c.scalar(select(accounts.c.user_id).where(accounts.c.user_id == user_id)):
                c.execute(update(accounts).where(accounts.c.user_id == user_id).values(**values))
            else:
                c.execute(insert(accounts).values(user_id=user_id, **values))

    def enqueue(self, user_id, kind, payload):
        command_id = str(uuid.uuid4())
        with self.engine.begin() as c:
            pending = c.scalar(select(func.count()).select_from(commands).where(
                commands.c.user_id == user_id, commands.c.status.in_(('pending', 'running'))))
            if pending >= 3:
                raise ValueError('Aguarde a solicitação atual terminar.')
            c.execute(insert(commands).values(id=command_id, user_id=user_id, kind=kind,
                payload_cipher=self.seal(payload), status='pending', created_at=time.time(),
                expires_at=time.time() + 60))
        return command_id

    def command(self, command_id, user_id):
        with self.engine.connect() as c:
            row = c.execute(select(commands).where(commands.c.id == command_id,
                                                   commands.c.user_id == user_id)).mappings().first()
        if not row:
            return None
        return {'id': row['id'], 'status': row['status'], 'error': row['error'],
                'result': self.unseal(row['result_cipher'])}

    def claim(self):
        with self.engine.begin() as c:
            row = c.execute(select(commands).where(commands.c.status == 'pending',
                commands.c.expires_at > time.time()).order_by(commands.c.created_at)
                .with_for_update(skip_locked=True).limit(1)).mappings().first()
            if not row:
                return None
            # Segredos saem do banco ao iniciar; nao repetimos comandos interrompidos.
            c.execute(update(commands).where(commands.c.id == row['id']).values(
                status='running', payload_cipher=None))
            result = dict(row)
            result['payload'] = self.unseal(row['payload_cipher'])
            result.pop('payload_cipher', None)
            return result

    def finish_command(self, command_id, *, result=None, error=None):
        with self.engine.begin() as c:
            c.execute(update(commands).where(commands.c.id == command_id).values(
                status='failed' if error else 'done', payload_cipher=None,
                result_cipher=self.seal(result) if result is not None else None, error=error))

    def _register_telegram(self, c, telegram_id, name, username=None):
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        upsert = pg_insert if self.engine.dialect.name == 'postgresql' else sqlite_insert
        candidate = str(uuid.uuid4())
        c.execute(insert(users).values(id=candidate, name=name, invite_hash=digest(secrets.token_urlsafe(48)),
            is_admin=False, disabled=False, created_at=time.time()))
        statement = upsert(customers).values(user_id=candidate, telegram_id=telegram_id,
            username=username, credits_available=0, credits_reserved=0)
        user_id = c.scalar(statement.on_conflict_do_update(index_elements=[customers.c.telegram_id],
            set_={'username': username}).returning(customers.c.user_id))
        if user_id != candidate:
            c.execute(delete(users).where(users.c.id == candidate))
        else:
            self._welcome_credit(c, user_id, telegram_id)
        user = c.execute(select(users).where(users.c.id == user_id)).mappings().one()
        if user['disabled']:
            raise ValueError('Este acesso foi bloqueado. Entre em contato com o responsável.')
        c.execute(update(users).where(users.c.id == user_id).values(name=name))
        token = secrets.token_urlsafe(32)
        c.execute(insert(tokens).values(token_hash=digest(token), user_id=user_id,
            expires_at=time.time() + 7 * 86400))
        return user_id, token

    def start_login(self, kind, payload, *, marketing_consent=False):
        if type(marketing_consent) is not bool:
            raise ValueError('Preferência inválida.')
        attempt_id, token = str(uuid.uuid4()), secrets.token_urlsafe(32)
        with self.engine.begin() as c:
            c.execute(update(heartbeat).where(heartbeat.c.id == 1).values(seen_at=heartbeat.c.seen_at))
            count = c.scalar(select(func.count()).select_from(login_attempts).where(
                login_attempts.c.expires_at > time.time(), login_attempts.c.user_id.is_(None)))
            if count >= 32:
                raise ValueError('Há muitos logins em andamento. Aguarde alguns instantes.')
            c.execute(insert(login_attempts).values(id=attempt_id, token_hash=digest(token),
                created_at=time.time(), expires_at=time.time() + 600, kind=kind,
                payload_cipher=self.seal(payload), command_status='pending',
                state_cipher=self.seal({'status': 'starting'})))
            c.execute(insert(login_contact_choices).values(attempt_id=attempt_id, consent=marketing_consent,
                chosen_at=time.time(), consent_version=CONSENT_VERSION, consent_text=CONSENT_TEXT))
        return token

    def login_state(self, token):
        with self.engine.connect() as c:
            row = c.execute(select(login_attempts).where(login_attempts.c.token_hash == digest(token),
                login_attempts.c.expires_at > time.time())).mappings().first()
            if not row:
                return None
            consent = c.scalar(select(login_contact_choices.c.consent).where(login_contact_choices.c.attempt_id == row['id']))
            return {'state': self.unseal(row['state_cipher']), 'command_status': row['command_status'],
                    'completed': bool(row['user_id']), 'contact_consent': bool(consent)}

    def take_login_access(self, token):
        with self.engine.begin() as c:
            row = c.execute(select(login_attempts).where(login_attempts.c.token_hash == digest(token),
                login_attempts.c.expires_at > time.time(), login_attempts.c.user_id.is_not(None))
                .with_for_update()).mappings().first()
            if not row or not row['access_cipher']:
                return None
            # Return only to the HttpOnly browser cookie, never in JSON.
            access = self.unseal(row['access_cipher'])
            c.execute(update(login_attempts).where(login_attempts.c.id == row['id']).values(access_cipher=None))
            return access

    def cancel_login(self, token):
        with self.engine.begin() as c:
            c.execute(update(login_attempts).where(login_attempts.c.token_hash == digest(token)).values(
                expires_at=0, payload_cipher=None, access_cipher=None))

    def set_login_contact_choice(self, token, consent):
        if type(consent) is not bool:
            raise ValueError('Preferência inválida.')
        with self.engine.begin() as c:
            attempt_id = c.scalar(update(login_attempts).where(login_attempts.c.token_hash == digest(token),
                login_attempts.c.expires_at > time.time(), login_attempts.c.user_id.is_(None))
                .values(expires_at=login_attempts.c.expires_at).returning(login_attempts.c.id))
            if not attempt_id:
                raise ValueError('O login terminou ou expirou. Altere sua preferência no painel.')
            values = dict(consent=consent, chosen_at=time.time(), consent_version=CONSENT_VERSION, consent_text=CONSENT_TEXT)
            if c.scalar(select(login_contact_choices.c.attempt_id).where(login_contact_choices.c.attempt_id == attempt_id)):
                c.execute(update(login_contact_choices).where(login_contact_choices.c.attempt_id == attempt_id).values(**values))
            else:
                c.execute(insert(login_contact_choices).values(attempt_id=attempt_id, **values))

    def enqueue_login(self, token, kind, payload):
        with self.engine.begin() as c:
            result = c.execute(update(login_attempts).where(login_attempts.c.token_hash == digest(token),
                login_attempts.c.expires_at > time.time(), login_attempts.c.user_id.is_(None),
                login_attempts.c.command_status.in_(('done','failed'))).values(kind=kind,
                    payload_cipher=self.seal(payload), command_status='pending'))
            if not result.rowcount:
                raise ValueError('Aguarde a solicitação ou inicie o login novamente.')

    def claim_login(self):
        with self.engine.begin() as c:
            row = c.execute(select(login_attempts).where(login_attempts.c.command_status == 'pending',
                login_attempts.c.expires_at > time.time(), login_attempts.c.user_id.is_(None))
                .order_by(login_attempts.c.created_at).with_for_update(skip_locked=True).limit(1)).mappings().first()
            if not row:
                return None
            c.execute(update(login_attempts).where(login_attempts.c.id == row['id']).values(
                command_status='running', payload_cipher=None))
            return {'id': row['id'], 'kind': row['kind'], 'payload': self.unseal(row['payload_cipher'])}

    def save_login_state(self, attempt_id, state):
        with self.engine.begin() as c:
            c.execute(update(login_attempts).where(login_attempts.c.id == attempt_id,
                login_attempts.c.user_id.is_(None)).values(state_cipher=self.seal(state)))

    def finish_login_command(self, attempt_id, error=None):
        with self.engine.begin() as c:
            values = {'command_status': 'failed' if error else 'done', 'payload_cipher': None}
            if error:
                values['state_cipher'] = self.seal({'status': 'error', 'error': error})
            c.execute(update(login_attempts).where(login_attempts.c.id == attempt_id,
                login_attempts.c.user_id.is_(None)).values(**values))

    def login_pending(self, attempt_id):
        with self.engine.connect() as c:
            return bool(c.scalar(select(login_attempts.c.id).where(login_attempts.c.id == attempt_id,
                login_attempts.c.expires_at > time.time(), login_attempts.c.user_id.is_(None))))

    def complete_login(self, attempt_id, telegram_id, name, username, session, *, phone=None):
        if type(telegram_id) is not int or telegram_id <= 0 or not session:
            raise ValueError('Conta Telegram inválida.')
        with self.engine.begin() as c:
            attempt = c.execute(update(login_attempts).where(login_attempts.c.id == attempt_id,
                login_attempts.c.expires_at > time.time(), login_attempts.c.user_id.is_(None))
                .values(command_status='done').returning(login_attempts.c.id)).first()
            if not attempt:
                raise ValueError('Login expirado. Entre com Telegram novamente.')
            user_id, token = self._register_telegram(c, telegram_id, name[:80], username)
            choice = c.execute(select(login_contact_choices).where(login_contact_choices.c.attempt_id == attempt_id)).mappings().first()
            previous = c.execute(select(contact_preferences).where(contact_preferences.c.user_id == user_id)).mappings().first()
            # An unchecked returning login does not silently revoke an earlier choice.
            # Withdrawal is explicit and remains available in the panel, even offline.
            if not previous or (choice and choice['consent']):
                self._set_contact_preference(c, user_id, bool(choice and choice['consent']), phone,
                    choice['consent_version'] if choice else CONSENT_VERSION,
                    choice['consent_text'] if choice else CONSENT_TEXT, 'signup')

            existing = c.execute(select(accounts).where(accounts.c.user_id == user_id)).mappings().first()
            # Keep an existing sender session/round intact when logging in from another browser.
            stored = not existing or not existing['session_cipher']
            if stored:
                values = {'session_cipher': self.seal(session),
                    'state_cipher': self.seal({'status':'connected', 'name':name})}
                if existing:
                    c.execute(update(accounts).where(accounts.c.user_id == user_id).values(**values))
                else:
                    c.execute(insert(accounts).values(user_id=user_id, **values))
            c.execute(update(login_attempts).where(login_attempts.c.id == attempt_id).values(
                user_id=user_id, access_cipher=self.seal(token), payload_cipher=None,
                state_cipher=self.seal({'status':'connected'}), command_status='done'))
            return stored

    def _set_contact_preference(self, c, user_id, consent, phone, version, wording, source):
        locked = c.scalar(update(customers).where(customers.c.user_id == user_id).values(
            credits_available=customers.c.credits_available).returning(customers.c.user_id))
        if not locked:
            raise ValueError('Conecte sua conta Telegram para concluir o cadastro primeiro.')
        previous = c.execute(select(contact_preferences).where(contact_preferences.c.user_id == user_id)).mappings().first()
        number = verified_phone(phone) if consent else None
        encrypted = self.seal(number) if number else (previous['phone_cipher'] if consent and previous and previous['consent'] else None)
        changed = not previous or previous['consent'] != consent or previous['consent_version'] != version
        now = time.time()
        values = dict(consent=consent, phone_cipher=encrypted, updated_at=now,
            granted_at=(now if changed else previous['granted_at']) if consent else (previous['granted_at'] if previous else None),
            withdrawn_at=now if previous and previous['consent'] and not consent else (previous['withdrawn_at'] if previous else None),
            consent_version=version, consent_text=wording)
        if previous:
            c.execute(update(contact_preferences).where(contact_preferences.c.user_id == user_id).values(**values))
        else:
            c.execute(insert(contact_preferences).values(user_id=user_id, **values))
        if changed:
            c.execute(insert(contact_events).values(id=str(uuid.uuid4()), user_id=user_id, consent=consent,
                occurred_at=now, consent_version=version, consent_text=wording, source=source))

    def set_contact_preference(self, user_id, consent, *, phone=None, version=CONSENT_VERSION, wording=CONSENT_TEXT):
        if type(consent) is not bool:
            raise ValueError('Preferência inválida.')
        with self.engine.begin() as c:
            self._set_contact_preference(c, user_id, consent, phone, version, wording, 'settings')
        return self.contact_preference(user_id)

    def contact_preference(self, user_id):
        with self.engine.connect() as c:
            row = c.execute(select(contact_preferences).where(contact_preferences.c.user_id == user_id)).mappings().first()
            return {'consent': bool(row and row['consent']), 'phone_available': bool(row and row['consent'] and row['phone_cipher'])}

    def customer(self, user_id):
        with self.engine.connect() as c:
            row = c.execute(select(customers).where(customers.c.user_id == user_id)).mappings().first()
            return dict(row) if row else None

    def bind_telegram(self, user_id, telegram_id, name=None, username=None):
        with self.engine.begin() as c:
            customer = c.execute(select(customers).where(customers.c.user_id == user_id)).mappings().first()
            if customer:
                if customer['telegram_id'] != telegram_id:
                    raise ValueError('Conecte a mesma conta Telegram usada para entrar no painel.')
                return
            # Existing administrator/legacy invitations can bind once and get the signup bonus.
            other = c.scalar(select(customers.c.user_id).where(customers.c.telegram_id == telegram_id))
            if other:
                raise ValueError('Esta conta Telegram já possui cadastro. Entre pelo botão Telegram.')
            c.execute(insert(customers).values(user_id=user_id, telegram_id=telegram_id,
                username=username, credits_available=0, credits_reserved=0))
            self._welcome_credit(c, user_id, telegram_id)

    def _welcome_credit(self, c, user_id, telegram_id):
        # Only the transaction creating this Telegram identity can grant its welcome bonus.
        if self.signup_credits:
            c.execute(update(customers).where(customers.c.user_id == user_id).values(
                credits_available=customers.c.credits_available + self.signup_credits))
            self._credit_event(c, user_id, 'welcome', self.signup_credits, 0,
                               'welcome:' + str(telegram_id))

    def _credit_event(self, c, user_id, kind, available, reserved, reference, round_id=None):
        c.execute(insert(credit_events).values(id=str(uuid.uuid4()), user_id=user_id, round_id=round_id,
            kind=kind, available_delta=available, reserved_delta=reserved, reference=reference,
            created_at=time.time()))

    def grant_credits(self, user_id, amount, reference):
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0 or not reference:
            raise ValueError('Informe uma quantidade positiva e uma referência única.')
        with self.engine.begin() as c:
            # A write lock also serializes grants, reservations and settlements on SQLite.
            row = c.execute(update(customers).where(customers.c.user_id == user_id).values(
                credits_available=customers.c.credits_available).returning(customers.c.user_id)).first()
            if not row:
                raise ValueError('Cliente não encontrado.')
            previous = c.execute(select(credit_events).where(credit_events.c.reference == reference)).mappings().first()
            if previous:
                if previous['user_id'] != user_id or previous['available_delta'] != amount or previous['kind'] != 'grant':
                    raise ValueError('Referência já utilizada para outra operação.')
                return
            c.execute(update(customers).where(customers.c.user_id == user_id).values(
                credits_available=customers.c.credits_available + amount))
            self._credit_event(c, user_id, 'grant', amount, 0, reference)

    def reserve_round(self, user_id, group_id, group_name, message, send, seconds, *, scheduled_for=None):
        round_id = str(uuid.uuid4())
        with self.engine.begin() as c:
            customer = c.execute(update(customers).where(customers.c.user_id == user_id).values(
                credits_available=customers.c.credits_available).returning(customers.c.user_id)).first()
            user = c.execute(select(users).where(users.c.id == user_id)).mappings().first()
            if not user or user['disabled']:
                raise ValueError('Acesso revogado.')
            # No public customer can bypass billing through a simulation or alternate endpoint.
            if not customer and not user['is_admin']:
                raise ValueError('Entre com Telegram e conecte sua conta antes de preparar.')
            active = c.scalar(select(rounds.c.id).where(rounds.c.user_id == user_id, rounds.c.status.in_(ACTIVE)).limit(1))
            if active:
                raise ValueError('Você já tem uma participação preparada.')
            charge = bool(send and customer)
            if charge:
                updated = c.execute(update(customers).where(customers.c.user_id == user_id,
                    customers.c.credits_available > 0).values(
                        credits_available=customers.c.credits_available - 1,
                        credits_reserved=customers.c.credits_reserved + 1))
                if not updated.rowcount:
                    raise ValueError('Você ainda não possui créditos disponíveis. Informe seu ID ao responsável.')
            c.execute(insert(rounds).values(id=round_id, user_id=user_id, group_id=group_id,
                group_name=group_name, message=message, send=send, status='reserved',
                created_at=time.time(), expires_at=time.time() + seconds))
            if scheduled_for is not None:
                c.execute(insert(round_schedules).values(round_id=round_id, scheduled_for=scheduled_for))
            if charge:
                c.execute(insert(credit_reservations).values(round_id=round_id, user_id=user_id, status='reserved'))
                self._credit_event(c, user_id, 'reserve', -1, 1, 'reserve:' + round_id, round_id)
        return round_id

    def _settle_credit(self, c, round_id, status):
        if status in ACTIVE:
            return
        # Claim settlement with an atomic conditional write: repeats cannot double charge/refund.
        target = 'consumed' if status == 'confirmed' else ('review' if status in ('uncertain','interrupted') else 'released')
        row = c.execute(update(credit_reservations).where(credit_reservations.c.round_id == round_id,
            credit_reservations.c.status == 'reserved').values(status=target).returning(credit_reservations.c.user_id)).first()
        if not row:
            return
        user_id = row[0]
        available, reserved = (0, 0) if target == 'review' else ((0, -1) if target == 'consumed' else (1, -1))
        if target != 'review':
            c.execute(update(customers).where(customers.c.user_id == user_id).values(
                credits_available=customers.c.credits_available + available,
                credits_reserved=customers.c.credits_reserved + reserved))
        self._credit_event(c, user_id, target, available, reserved, target + ':' + round_id, round_id)

    def update_round(self, round_id, *, only_active=False, **values):
        with self.engine.begin() as c:
            query = update(rounds).where(rounds.c.id == round_id)
            # Terminal results are immutable, including when housekeeping retries persistence.
            query = query.where(rounds.c.status.in_(ACTIVE))
            changed = c.execute(query.values(**values))
            if changed.rowcount and 'status' in values:
                self._settle_credit(c, round_id, values['status'])

    def save_round_feedback(self, user_id, round_id, position, group_size):
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        create = pg_insert if self.engine.dialect.name == 'postgresql' else sqlite_insert
        with self.engine.begin() as c:
            eligible = c.scalar(select(rounds.c.id).where(rounds.c.id == round_id,
                rounds.c.user_id == user_id, rounds.c.send.is_(True), rounds.c.status == 'confirmed'))
            if not eligible:
                return False
            values = {'position': position, 'group_size': group_size}
            c.execute(create(round_feedback).values(round_id=round_id, **values)
                .on_conflict_do_update(index_elements=['round_id'], set_=values))
            return True

    def history(self, user_id):
        with self.engine.connect() as c:
            return [dict(row) for row in c.execute(select(rounds, round_schedules.c.scheduled_for,
                round_schedules.c.attempt_count, round_schedules.c.refusal_count,
                round_schedules.c.error_type, round_feedback.c.position, round_feedback.c.group_size)
                .select_from(rounds.outerjoin(round_schedules).outerjoin(round_feedback))
                .where(rounds.c.user_id == user_id).order_by(rounds.c.created_at.desc()).limit(20)).mappings()]

    def save_schedule_result(self, round_id, result):
        with self.engine.begin() as c:
            c.execute(update(round_schedules).where(round_schedules.c.round_id == round_id).values(
                attempt_count=result.get('attempt_count', 0), refusal_count=result.get('refusal_count', 0),
                error_type=result.get('error_type')))

    def save_attempt_metrics(self, round_id, result):
        from .attempt_metrics import summarize
        from sqlalchemy.dialects.postgresql import insert as pg_insert
        from sqlalchemy.dialects.sqlite import insert as sqlite_insert
        trace = summarize(result)
        if trace is None:
            return
        create = pg_insert if self.engine.dialect.name == 'postgresql' else sqlite_insert
        with self.engine.begin() as c:
            c.execute(create(attempt_metrics).values(round_id=round_id,
                trace=json.dumps(trace, separators=(',', ':'), allow_nan=False)
            ).on_conflict_do_nothing(index_elements=['round_id']))

    def check_telegram_hold(self, telegram_id):
        with self.engine.connect() as c:
            hold = c.execute(select(telegram_holds).where(telegram_holds.c.telegram_id == telegram_id)).mappings().first()
        if hold and (hold['manual_review'] or hold['until_at'] > time.time()):
            raise ValueError('O Telegram pediu uma pausa nesta conta. Aguarde o prazo informado ou solicite uma revisão se não houver prazo.')

    def save_telegram_hold(self, telegram_id, error_type, seconds=None):
        # One worker owns Telegram. Durably keep the longest pause, including across restarts.
        with self.engine.begin() as c:
            previous = c.execute(select(telegram_holds).where(telegram_holds.c.telegram_id == telegram_id)).mappings().first()
            values = dict(until_at=max(time.time() + (seconds or 0) + 2, previous['until_at'] if previous else 0),
                manual_review=seconds is None or bool(previous and previous['manual_review']), error_type=error_type)
            if previous:
                c.execute(update(telegram_holds).where(telegram_holds.c.telegram_id == telegram_id).values(**values))
            else:
                c.execute(insert(telegram_holds).values(telegram_id=telegram_id, **values))

    def pulse(self):
        with self.engine.begin() as c:
            if c.scalar(select(heartbeat.c.id).where(heartbeat.c.id == 1)):
                c.execute(update(heartbeat).where(heartbeat.c.id == 1).values(seen_at=time.time()))
            else:
                c.execute(insert(heartbeat).values(id=1, seen_at=time.time()))

    def worker_online(self):
        with self.engine.connect() as c:
            seen = c.scalar(select(heartbeat.c.seen_at).where(heartbeat.c.id == 1))
        return bool(seen and time.time() - seen < 15)

    def recover(self):
        with self.engine.begin() as c:
            pending = c.scalars(select(rounds.c.id).where(rounds.c.status.in_(ACTIVE))).all()
            c.execute(update(rounds).where(rounds.c.status.in_(ACTIVE)).values(
                status='interrupted', error='Serviço reiniciado. Crédito reservado para conferência do envio.'))
            for round_id in pending:
                self._settle_credit(c, round_id, 'interrupted')
            c.execute(update(commands).where(commands.c.status == 'running').values(
                status='failed', payload_cipher=None, error='Solicitação interrompida pelo reinício. Tente novamente.'))
            c.execute(delete(login_contact_choices))
            c.execute(delete(login_attempts))
            # QR e estados de login pendentes nao sobrevivem ao processo.
            c.execute(update(accounts).values(state_cipher=self.seal({'status': 'disconnected'})))

    def maintenance(self):
        now = time.time()
        with self.engine.begin() as c:
            c.execute(update(commands).where(commands.c.status == 'pending',
                commands.c.expires_at <= now).values(status='failed', payload_cipher=None,
                error='Solicitação expirou. Tente novamente.'))
            c.execute(delete(commands).where(commands.c.created_at < now - 86400))
            c.execute(delete(login_contact_choices).where(login_contact_choices.c.attempt_id.in_(
                select(login_attempts.c.id).where(login_attempts.c.expires_at < now))))
            c.execute(delete(login_attempts).where(login_attempts.c.expires_at < now))
            c.execute(delete(tokens).where(tokens.c.expires_at < now))
            c.execute(delete(limits).where(limits.c.expires_at < now))

    def rate_limit(self, key, maximum, seconds=60):
        now = time.time()
        row_id = digest(key) + ':' + str(int(now // seconds))
        if self.engine.dialect.name == 'postgresql':
            from sqlalchemy.dialects.postgresql import insert as upsert
        else:
            from sqlalchemy.dialects.sqlite import insert as upsert
        statement = upsert(limits).values(id=row_id, hits=1, expires_at=now + seconds * 2)
        statement = statement.on_conflict_do_update(index_elements=[limits.c.id],
            set_={'hits': limits.c.hits + 1}).returning(limits.c.hits)
        with self.engine.begin() as c:
            hits = c.scalar(statement)
        return hits <= maximum
