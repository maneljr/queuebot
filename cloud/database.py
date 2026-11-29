import hashlib
import json
import secrets
import time
import uuid

from cryptography.fernet import Fernet
from sqlalchemy import (BigInteger, Boolean, Column, Float, ForeignKey, Integer,
                        MetaData, String, Table, Text, create_engine, delete,
                        func, insert, select, text, update)
from sqlalchemy.pool import StaticPool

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
heartbeat = Table('qb_worker', metadata,
    Column('id', Integer, primary_key=True), Column('seen_at', Float, nullable=False))
limits = Table('qb_rate_limits', metadata,
    Column('id', String(96), primary_key=True), Column('hits', Integer, nullable=False),
    Column('expires_at', Float, nullable=False))
ACTIVE = ('reserved', 'waiting_open', 'waiting_block')


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Database:
    def __init__(self, url, key):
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
                users.c.is_admin, users.c.disabled).order_by(users.c.created_at)).mappings()]

    def user(self, user_id):
        with self.engine.connect() as c:
            row = c.execute(select(users).where(users.c.id == user_id)).mappings().first()
            return dict(row) if row else None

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

    def reserve_round(self, user_id, group_id, group_name, message, send, seconds):
        round_id = str(uuid.uuid4())
        with self.engine.begin() as c:
            c.execute(insert(rounds).values(id=round_id, user_id=user_id, group_id=group_id,
                group_name=group_name, message=message, send=send, status='reserved',
                created_at=time.time(), expires_at=time.time() + seconds))
        return round_id

    def update_round(self, round_id, *, only_active=False, **values):
        with self.engine.begin() as c:
            query = update(rounds).where(rounds.c.id == round_id)
            if only_active:
                query = query.where(rounds.c.status.in_(ACTIVE))
            c.execute(query.values(**values))

    def history(self, user_id):
        with self.engine.connect() as c:
            return [dict(row) for row in c.execute(select(rounds).where(rounds.c.user_id == user_id)
                .order_by(rounds.c.created_at.desc()).limit(20)).mappings()]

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
            c.execute(update(rounds).where(rounds.c.status.in_(ACTIVE)).values(
                status='interrupted', error='Serviço reiniciado. Confira o histórico antes de preparar novamente.'))
            c.execute(update(commands).where(commands.c.status == 'running').values(
                status='failed', payload_cipher=None, error='Solicitação interrompida pelo reinício. Tente novamente.'))
            # QR e estados de login pendentes nao sobrevivem ao processo.
            c.execute(update(accounts).values(state_cipher=self.seal({'status': 'disconnected'})))

    def maintenance(self):
        now = time.time()
        with self.engine.begin() as c:
            c.execute(update(commands).where(commands.c.status == 'pending',
                commands.c.expires_at <= now).values(status='failed', payload_cipher=None,
                error='Solicitação expirou. Tente novamente.'))
            c.execute(delete(commands).where(commands.c.created_at < now - 86400))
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
