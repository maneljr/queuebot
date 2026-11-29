"""Estado e persistencia independentes do cliente Telegram."""
import sqlite3
from datetime import datetime, timezone


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def text_allowed(channel):
    if getattr(channel, 'creator', False) or getattr(channel, 'admin_rights', None):
        raise ValueError('A conta participante deve ser membro comum, sem administracao.')
    if getattr(channel, 'left', False):
        return False
    now = datetime.now(timezone.utc)
    for name in ('default_banned_rights', 'banned_rights'):
        rights = getattr(channel, name, None)
        if rights is None:
            continue
        until = getattr(rights, 'until_date', None)
        # Unix epoch representa restricao permanente.
        if until and until.timestamp() > 0 and until <= now:
            continue
        if any(getattr(rights, flag, False)
               for flag in ('view_messages', 'send_messages', 'send_plain')):
            return False
    return True


class Gate:
    def __init__(self):
        self.previous = None
        self.claimed = False

    def update(self, allowed):
        opened = self.previous is False and allowed is True
        self.previous = allowed
        if opened and not self.claimed:
            self.claimed = True
            return True
        return False


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute('''CREATE TABLE IF NOT EXISTS rounds (
            round_id TEXT PRIMARY KEY, group_id INTEGER, mode TEXT,
            status TEXT, created_utc TEXT, event_utc TEXT,
            check_ms REAL, event_to_send_ms REAL, send_to_ack_ms REAL,
            message_id INTEGER, error_type TEXT)''')
        self.db.commit()
        # Migracao aditiva: preserva historico e IDs de rodadas ja reservados.
        columns = {row[1] for row in self.db.execute('PRAGMA table_info(rounds)')}
        for name, sql_type in {
            'strategy': "TEXT NOT NULL DEFAULT 'baseline'",
            'permission_source': 'TEXT',
            'permission_rpc_count': 'INTEGER',
            'pre_send_commit_ms': 'REAL',
            'persistence_policy': "TEXT NOT NULL DEFAULT 'pre_send'",
        }.items():
            if name not in columns:
                self.db.execute(f'ALTER TABLE rounds ADD COLUMN {name} {sql_type}')
        self.db.commit()

    def reserve(self, round_id, group_id, mode, strategy='baseline'):
        try:
            self.db.execute('INSERT INTO rounds '
                            '(round_id,group_id,mode,status,created_utc,strategy,persistence_policy) '
                            'VALUES (?,?,?,?,?,?,?)',
                            (round_id, group_id, mode, 'reserved', utc_now(), strategy, 'post_send'))
            self.db.commit()
        except sqlite3.IntegrityError:
            self.db.rollback()
            raise ValueError('Rodada ja utilizada. Consulte report; nao sera reenviada.') from None

    def update(self, round_id, **values):
        allowed = {'status', 'event_utc', 'check_ms', 'event_to_send_ms',
                   'send_to_ack_ms', 'message_id', 'error_type', 'permission_source',
                   'permission_rpc_count', 'pre_send_commit_ms'}
        if not values or not set(values) <= allowed:
            raise ValueError('Colunas invalidas')
        self.db.execute('UPDATE rounds SET ' + ','.join(f'{k}=?' for k in values)
                        + ' WHERE round_id=?', (*values.values(), round_id))
        self.db.commit()
