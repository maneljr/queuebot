"""Server schedule contract: a naive form date is explicitly Brasilia, never browser time."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BRASILIA = ZoneInfo('America/Sao_Paulo')


def schedule_plan(mode='event', scheduled_for=None, *, now=None):
    if mode not in ('event', 'scheduled'):
        raise ValueError('Escolha como o envio deve funcionar.')
    if mode == 'event':
        if scheduled_for is not None:
            raise ValueError('O modo por evento não recebe horário agendado.')
        return None
    if not isinstance(scheduled_for, str):
        raise ValueError('Informe a data e o horário da abertura em Brasília.')
    try:
        target = datetime.fromisoformat(scheduled_for)
    except ValueError:
        raise ValueError('Revise a data e o horário da abertura.') from None
    if target.tzinfo is None:
        target = target.replace(tzinfo=BRASILIA)
    current = now or datetime.now(timezone.utc)
    if not current < target <= current + timedelta(hours=24):
        raise ValueError('Escolha uma abertura futura, nas próximas 24 horas (Brasília).')
    return target.astimezone(timezone.utc)
