"""Windows scheduling input and private account pauses; shared send engine lives in cloud."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from telethon import errors
from cloud.scheduled_engine import (BRASILIA, EARLY_SECONDS, LATE_SECONDS, INTERVAL_SECONDS,
    MAX_ATTEMPTS, WAIT_ERRORS, CLOSED_ERRORS, Schedule, ScheduledSender, message_id)


def parse_schedule(value, now=None):
    current = (now or datetime.now(timezone.utc)).astimezone(BRASILIA)
    value = value.strip()
    parsed = None
    for pattern in ('%d/%m/%Y %H:%M:%S', '%d/%m/%Y %H:%M', '%H:%M:%S', '%H:%M', '%Hh'):
        try:
            candidate = datetime.strptime(value, pattern)
        except ValueError:
            continue
        if '%d' not in pattern:
            candidate = candidate.replace(year=current.year,month=current.month,day=current.day)
        parsed = candidate.replace(tzinfo=BRASILIA)
        break
    if parsed is None:
        raise ValueError('Use 20:00 ou a data completa: 10/12/2026 20:00.')
    if parsed <= current:
        raise ValueError('Esse horário já passou hoje. Para outro dia, informe a data completa.')
    if parsed-current > timedelta(hours=24):
        raise ValueError('Escolha um horário nas próximas 24 horas.')
    return Schedule(parsed.astimezone(timezone.utc))


def format_time(value):
    return value.astimezone(BRASILIA).strftime('%d/%m/%Y %H:%M:%S')+' (Brasília)'


def _holds(home):
    path = Path(home)/'send_holds.json'
    return path, json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def check_hold(home, user_id, now=None):
    _, holds = _holds(home)
    hold = holds.get(str(user_id))
    if not hold:
        return
    if hold.get('manual_review_required'):
        raise ValueError('O Telegram restringiu os envios desta conta sem informar prazo. Verifique a conta no Telegram antes de voltar a preparar mensagens.')
    remaining = (datetime.fromisoformat(hold['until_utc'])-(now or datetime.now(timezone.utc))).total_seconds()
    if remaining > 0:
        raise ValueError(f'O Telegram pediu uma pausa. Aguarde mais {math.ceil(remaining)} segundos antes de preparar outro envio.')


def persist_wait(home, user_id, error, now=None):
    path, holds = _holds(home)
    key = str(user_id)
    previous = holds.get(key,{})
    if isinstance(error,errors.PeerFloodError):
        holds[key] = dict(manual_review_required=True,error_type=type(error).__name__)
    elif not previous.get('manual_review_required'):
        until = (now or datetime.now(timezone.utc))+timedelta(seconds=int(error.seconds)+2)
        if previous.get('until_utc'):
            until = max(until,datetime.fromisoformat(previous['until_utc']))
        holds[key] = dict(until_utc=until.isoformat(),error_type=type(error).__name__)
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(holds,indent=2),encoding='utf-8')
    temporary.replace(path)


class ProtectedClient:
    """Share rate holds between event and scheduled sends in this local profile."""
    def __init__(self, client, home, user_id):
        self.client, self.home, self.user_id = client, home, user_id

    def __getattr__(self,name):
        return getattr(self.client,name)

    async def __call__(self,request):
        try:
            return await self.client(request)
        except (*WAIT_ERRORS,errors.PeerFloodError) as exc:
            persist_wait(self.home,self.user_id,exc)
            raise
