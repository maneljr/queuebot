"""Administrative queries and atomic, audited operations. No Telegram hot-path work."""
import json
import math
import statistics
import time
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import (DateTime, Float, String, and_, case, cast, delete, func,
                        insert, or_, select, update)

from .database import (ACTIVE, accounts, round_feedback, admin_audit, commands, contact_preferences,
    credit_events, credit_reservations, customers, heartbeat, login_attempts, rounds, round_schedules, attempt_metrics, tokens, users)

TZ = ZoneInfo('America/Sao_Paulo')


def period(start, end):
    today = datetime.now(TZ).date()
    end = end or today
    start = start or (end - timedelta(days=6))
    if start > end or (end-start).days > 89:
        raise ValueError('Escolha um período de até 90 dias, com início anterior ao fim.')
    bins = []
    day = start
    while day <= end:
        a = datetime.combine(day, datetime.min.time(), TZ).timestamp()
        b = datetime.combine(day+timedelta(days=1), datetime.min.time(), TZ).timestamp()
        bins.append((day.isoformat(), a, b))
        day += timedelta(days=1)
    return bins


class AdminService:
    def __init__(self, db):
        self.db = db

    def _actor(self, c, actor):
        if not c.scalar(select(users.c.id).where(users.c.id == actor,
                users.c.is_admin.is_(True), users.c.disabled.is_(False)).with_for_update()):
            raise ValueError('O acesso administrativo foi revogado.')

    def _previous(self, c, actor, action, target, reference, details):
        previous = c.execute(select(admin_audit).where(admin_audit.c.reference == reference)).mappings().first()
        if not previous:
            return False
        if (previous['actor_id'], previous['action'], previous['target_id'], json.loads(previous['details'])) != (actor, action, target, details):
            raise ValueError('A referência já foi usada em outra operação.')
        return True

    def _audit(self, c, actor, action, target, reference, details):
        c.execute(insert(admin_audit).values(id=str(uuid.uuid4()), actor_id=actor, action=action,
            target_id=target, reference=reference, details=json.dumps(details, ensure_ascii=False), created_at=time.time()))

    def grant(self, actor, target, amount, reference, reason):
        details = {'amount': amount, 'reason': reason}
        with self.db.engine.begin() as c:
            self._actor(c, actor)
            if self._previous(c, actor, 'grant', target, reference, details):
                return {'already_applied': True}
            customer = c.scalar(update(customers).where(customers.c.user_id == target).values(
                credits_available=customers.c.credits_available).returning(customers.c.user_id))
            if not customer:
                raise ValueError('Este acesso ainda não tem cadastro de cliente vinculado ao Telegram.')
            old = c.execute(select(credit_events).where(credit_events.c.reference == reference)).mappings().first()
            if old:
                if old['kind'] != 'grant' or old['user_id'] != target or old['available_delta'] != amount:
                    raise ValueError('A referência já foi usada em outra operação.')
                return {'already_applied': True}
            c.execute(update(customers).where(customers.c.user_id == target).values(
                credits_available=customers.c.credits_available + amount))
            self.db._credit_event(c, target, 'grant', amount, 0, reference)
            self._audit(c, actor, 'grant', target, reference, details)
        return {'already_applied': False}

    def access(self, actor, target, blocked, reference, reason):
        details = {'blocked': blocked, 'reason': reason}
        with self.db.engine.begin() as c:
            self._actor(c, actor)
            if self._previous(c, actor, 'access', target, reference, details):
                return {'already_applied': True}
            row = c.execute(select(users).where(users.c.id == target).with_for_update()).mappings().first()
            if not row:
                raise ValueError('Cliente não encontrado.')
            if row['is_admin'] or target == actor:
                raise ValueError('Administradores não podem ser bloqueados por esta área.')
            c.execute(update(users).where(users.c.id == target).values(disabled=blocked))
            if blocked:
                c.execute(delete(tokens).where(tokens.c.user_id == target))
                c.execute(update(commands).where(commands.c.user_id == target,
                    commands.c.status.in_(('pending','running'))).values(status='failed', payload_cipher=None,
                    error='Acesso bloqueado pela administração.'))
            self._audit(c, actor, 'access', target, reference, details)
        return {'already_applied': False}

    def resolve(self, actor, round_id, sent, reference, reason):
        desired = 'consumed' if sent else 'released'
        details = {'sent': sent, 'reason': reason, 'round_id': round_id}
        with self.db.engine.begin() as c:
            self._actor(c, actor)
            # Conditional write serializes settlement even on SQLite.
            row = c.execute(update(credit_reservations).where(credit_reservations.c.round_id == round_id,
                credit_reservations.c.status == 'review').values(status=desired)
                .returning(credit_reservations.c.user_id)).first()
            if not row:
                status = c.scalar(select(credit_reservations.c.status).where(credit_reservations.c.round_id == round_id))
                if status == desired:
                    return {'already_applied': True}
                raise ValueError('A participação não tem reserva em conferência ou já recebeu outra decisão.')
            target = row[0]
            if self._previous(c, actor, 'resolve', target, reference, details):
                raise ValueError('A operação já foi registrada; atualize a lista.')
            status = c.scalar(select(rounds.c.status).where(rounds.c.id == round_id))
            if status not in ('uncertain','interrupted'):
                raise ValueError('A participação ainda não pode ser conferida.')
            available = 0 if sent else 1
            changed = c.execute(update(customers).where(customers.c.user_id == target,
                customers.c.credits_reserved >= 1).values(credits_available=customers.c.credits_available+available,
                    credits_reserved=customers.c.credits_reserved-1))
            if not changed.rowcount:
                raise ValueError('O saldo reservado está inconsistente. Confira o histórico de créditos.')
            self.db._credit_event(c, target, desired, available, -1, desired+':'+round_id, round_id)
            self._audit(c, actor, 'resolve', target, reference, details)
        return {'already_applied': False}

    def _event_epoch(self):
        if self.db.engine.dialect.name == 'postgresql':
            return func.extract('epoch', cast(func.nullif(rounds.c.event_at,''), DateTime(timezone=True)))
        return cast(func.strftime('%s', rounds.c.event_at), Float)

    def overview(self, bins):
        begin, end = bins[0][1], bins[-1][2]
        in_period = lambda col: and_(col >= begin, col < end)
        day = lambda col: case(*[(and_(col >= a, col < b), label) for label,a,b in bins], else_=None)
        population = users.c.is_admin.is_(False)
        epoch = self._event_epoch()
        confirmed = and_(rounds.c.send.is_(True), rounds.c.status == 'confirmed', in_period(epoch))
        joins = rounds.join(users, rounds.c.user_id == users.c.id)
        with self.db.engine.connect() as c:
            total, enabled, blocked, new = c.execute(select(func.count(),
                func.count().filter(users.c.disabled.is_(False)), func.count().filter(users.c.disabled.is_(True)),
                func.count().filter(in_period(users.c.created_at))).select_from(users).where(population)).one()
            verified, available, reserved = c.execute(select(func.count(), func.coalesce(func.sum(customers.c.credits_available),0),
                func.coalesce(func.sum(customers.c.credits_reserved),0)).select_from(customers.join(users, customers.c.user_id == users.c.id)).where(population)).one()
            prepared, real, simulations, participants = c.execute(select(func.count(), func.count().filter(rounds.c.send.is_(True)),
                func.count().filter(rounds.c.send.is_(False)), func.count(func.distinct(rounds.c.user_id)))
                .select_from(joins).where(population, in_period(rounds.c.created_at))).one()
            confirmed_count = c.scalar(select(func.count()).select_from(joins).where(population, confirmed))
            review = c.scalar(select(func.count()).select_from(credit_reservations.join(users, credit_reservations.c.user_id == users.c.id))
                .where(population, credit_reservations.c.status == 'review'))
            active = c.scalar(select(func.count()).select_from(joins).where(population, rounds.c.status.in_(ACTIVE)))
            session_count = c.scalar(select(func.count()).select_from(accounts.join(users, accounts.c.user_id == users.c.id))
                .where(population, users.c.disabled.is_(False), accounts.c.session_cipher.is_not(None)))
            consented = c.scalar(select(func.count()).select_from(contact_preferences.join(users, contact_preferences.c.user_id == users.c.id))
                .where(population, contact_preferences.c.consent.is_(True)))
            series = {label: {'date':label, 'signups':0, 'real':0, 'simulation':0, 'confirmed':0} for label,_,_ in bins}
            d = day(users.c.created_at)
            for label, count in c.execute(select(d,func.count()).where(population, in_period(users.c.created_at)).group_by(d)):
                series[label]['signups'] = count
            d = day(rounds.c.created_at)
            for label, send, count in c.execute(select(d, rounds.c.send, func.count()).select_from(joins)
                    .where(population, in_period(rounds.c.created_at)).group_by(d,rounds.c.send)):
                series[label]['real' if send else 'simulation'] = count
            d = day(epoch)
            for label, count in c.execute(select(d,func.count()).select_from(joins).where(population,confirmed).group_by(d)):
                series[label]['confirmed'] = count
            outcomes = dict(c.execute(select(rounds.c.status,func.count()).select_from(joins)
                .where(population,in_period(rounds.c.created_at)).group_by(rounds.c.status)).all())
            timings = c.execute(select(rounds.c.event_to_send_ms,rounds.c.send_to_ack_ms).select_from(joins)
                .where(population, confirmed).order_by(rounds.c.event_at.desc()).limit(20000)).all()
            seen = c.scalar(select(func.max(heartbeat.c.seen_at)))
            pending, running = c.execute(select(func.count().filter(commands.c.status=='pending'),
                func.count().filter(commands.c.status=='running')).where(commands.c.expires_at > time.time())).one()
            pending_logins = c.scalar(select(func.count()).select_from(login_attempts).where(
                login_attempts.c.user_id.is_(None),login_attempts.c.expires_at > time.time()))
        def metrics(index):
            values = sorted(float(t[index]) for t in timings if t[index] is not None and math.isfinite(float(t[index])) and t[index] >= 0)
            if not values: return {'p50':None,'p95':None,'samples':0}
            position=(len(values)-1)*.95
            p95=values[math.floor(position)]+(values[math.ceil(position)]-values[math.floor(position)])*(position%1)
            return {'p50':statistics.median(values),'p95':p95,'samples':len(values)}
        age=max(0,time.time()-seen) if seen else None
        return {'period':{'start':bins[0][0],'end':bins[-1][0],'timezone':'America/Sao_Paulo'},'as_of':time.time(),
            'totals':dict(accounts=total,enabled=enabled,blocked=blocked,verified=verified,unlinked=total-verified,
                available=available,reserved=reserved,sessions_saved=session_count,review=review,active_rounds=active,consented=consented),
            'period_metrics':dict(signups=new,participants=participants,prepared=prepared,real=real,simulations=simulations,confirmed=confirmed_count),
            'series':list(series.values()),'outcomes':outcomes,'latency':{'event_to_send':metrics(0),'send_to_ack':metrics(1)},
            'service':dict(online=age is not None and age<15,heartbeat_age_seconds=age,pending_commands=pending,running_commands=running,pending_logins=pending_logins)}

    def _customer_select(self):
        activity=select(rounds.c.user_id,func.count().label('participations'),func.max(rounds.c.created_at).label('last_round')).group_by(rounds.c.user_id).subquery()
        join=users.outerjoin(customers,users.c.id==customers.c.user_id).outerjoin(accounts,users.c.id==accounts.c.user_id).outerjoin(activity,users.c.id==activity.c.user_id).outerjoin(contact_preferences,users.c.id==contact_preferences.c.user_id)
        fields=[users.c.id,users.c.name,users.c.disabled,users.c.is_admin,users.c.created_at,customers.c.telegram_id,customers.c.username,
            customers.c.credits_available,customers.c.credits_reserved,accounts.c.session_cipher.is_not(None).label('session_saved'),
            func.coalesce(activity.c.participations,0).label('participations'),activity.c.last_round,
            func.coalesce(contact_preferences.c.consent,False).label('contact_consent')]
        return join,fields

    def customer_list(self, q='', status='all', credit='all', order='newest', page=1, size=20, bins=None):
        join,fields=self._customer_select()
        conditions=[users.c.is_admin.is_(False)]
        if q:
            conditions.append(or_(users.c.name.icontains(q,autoescape=True),users.c.id.icontains(q,autoescape=True),
                customers.c.username.icontains(q,autoescape=True),cast(customers.c.telegram_id,String).contains(q,autoescape=True)))
        if status=='enabled': conditions.append(users.c.disabled.is_(False))
        elif status=='blocked': conditions.append(users.c.disabled.is_(True))
        elif status=='unlinked': conditions.append(customers.c.user_id.is_(None))
        if credit=='zero': conditions.append(customers.c.credits_available==0)
        elif credit=='positive': conditions.append(customers.c.credits_available>0)
        elif credit=='reserved': conditions.append(customers.c.credits_reserved>0)
        if bins: conditions += [users.c.created_at>=bins[0][1],users.c.created_at<bins[-1][2]]
        ordering={'newest':users.c.created_at.desc(),'oldest':users.c.created_at.asc(),'credits':customers.c.credits_available.desc().nulls_last(),
            'participations':fields[10].desc()}[order]
        with self.db.engine.connect() as c:
            count=c.scalar(select(func.count()).select_from(join).where(*conditions))
            rows=c.execute(select(*fields).select_from(join).where(*conditions).order_by(ordering,users.c.id).limit(size).offset((page-1)*size)).mappings().all()
        return {'items':[dict(r) for r in rows],'total':count,'page':page,'size':size}

    def customer_detail(self, user_id):
        join,fields=self._customer_select()
        with self.db.engine.connect() as c:
            row=c.execute(select(*fields).select_from(join).where(users.c.id==user_id)).mappings().first()
            if not row: raise ValueError('Cliente não encontrado.')
            credits=c.execute(select(credit_events.c.id,credit_events.c.kind,credit_events.c.available_delta,credit_events.c.reserved_delta,
                credit_events.c.reference,credit_events.c.created_at).where(credit_events.c.user_id==user_id).order_by(credit_events.c.created_at.desc()).limit(30)).mappings().all()
            history=c.execute(select(rounds.c.id,rounds.c.group_name,rounds.c.status,rounds.c.send,rounds.c.created_at)
                .where(rounds.c.user_id==user_id).order_by(rounds.c.created_at.desc()).limit(20)).mappings().all()
        return {'customer':dict(row),'credits':[dict(x) for x in credits],'rounds':[dict(x) for x in history]}

    def round_list(self, bins, q='', status='all', mode='all', page=1,size=20):
        join=rounds.join(users,rounds.c.user_id==users.c.id).outerjoin(credit_reservations,rounds.c.id==credit_reservations.c.round_id).outerjoin(round_schedules, rounds.c.id==round_schedules.c.round_id)
        conditions=[users.c.is_admin.is_(False)]
        # Review queue is global: do not hide older unresolved credits behind a date range.
        if status=='review': conditions.append(credit_reservations.c.status=='review')
        else: conditions += [rounds.c.created_at>=bins[0][1],rounds.c.created_at<bins[-1][2]]
        if status=='active': conditions.append(rounds.c.status.in_(ACTIVE))
        elif status not in ('all','review'): conditions.append(rounds.c.status==status)
        if mode!='all': conditions.append(rounds.c.send.is_(mode=='real'))
        if q: conditions.append(or_(users.c.name.icontains(q,autoescape=True),rounds.c.group_name.icontains(q,autoescape=True),rounds.c.user_id.icontains(q,autoescape=True)))
        fields=[rounds.c.id,rounds.c.user_id,users.c.name,rounds.c.group_name,rounds.c.created_at,rounds.c.event_at,
            rounds.c.status,rounds.c.send,rounds.c.event_to_send_ms,rounds.c.send_to_ack_ms,credit_reservations.c.status.label('credit_status'),round_schedules.c.scheduled_for,round_schedules.c.attempt_count,round_schedules.c.refusal_count]
        with self.db.engine.connect() as c:
            total=c.scalar(select(func.count()).select_from(join).where(*conditions))
            rows=c.execute(select(*fields).select_from(join).where(*conditions).order_by(rounds.c.created_at.desc(),rounds.c.id)
                .limit(size).offset((page-1)*size)).mappings().all()
        return {'items':[dict(x) for x in rows],'total':total,'page':page,'size':size}

    def round_detail(self, round_id):
        join=rounds.join(users,rounds.c.user_id==users.c.id).outerjoin(credit_reservations,rounds.c.id==credit_reservations.c.round_id).outerjoin(round_schedules, rounds.c.id==round_schedules.c.round_id)
        with self.db.engine.connect() as c:
            row=c.execute(select(rounds,users.c.name,credit_reservations.c.status.label('credit_status'),round_schedules.c.scheduled_for,round_schedules.c.attempt_count,round_schedules.c.refusal_count,round_schedules.c.error_type).select_from(join).where(rounds.c.id==round_id)).mappings().first()
            trace = c.scalar(select(attempt_metrics.c.trace).where(
                attempt_metrics.c.round_id == round_id)) if row and row['attempt_count'] else None
            feedback = c.execute(select(round_feedback.c.position, round_feedback.c.group_size)
                .where(round_feedback.c.round_id == round_id)).mappings().first() if row else None
        if not row: raise ValueError('Participação não encontrada.')
        return dict(row, feedback=dict(feedback) if feedback else None, telemetry=json.loads(trace) if trace else None)

    def ledger(self,bins,q='',kind='all',page=1,size=20):
        join=credit_events.join(users,credit_events.c.user_id==users.c.id)
        conditions=[credit_events.c.created_at>=bins[0][1],credit_events.c.created_at<bins[-1][2],users.c.is_admin.is_(False)]
        if kind!='all': conditions.append(credit_events.c.kind==kind)
        if q: conditions.append(or_(users.c.name.icontains(q,autoescape=True),credit_events.c.reference.icontains(q,autoescape=True),credit_events.c.user_id.icontains(q,autoescape=True)))
        with self.db.engine.connect() as c:
            total=c.scalar(select(func.count()).select_from(join).where(*conditions))
            rows=c.execute(select(credit_events,users.c.name).select_from(join).where(*conditions)
                .order_by(credit_events.c.created_at.desc(),credit_events.c.id).limit(size).offset((page-1)*size)).mappings().all()
        return {'items':[dict(x) for x in rows],'total':total,'page':page,'size':size}

    def audit(self,page=1,size=20):
        with self.db.engine.connect() as c:
            total=c.scalar(select(func.count()).select_from(admin_audit))
            rows=c.execute(select(admin_audit,users.c.name.label('actor_name')).select_from(admin_audit.join(users,admin_audit.c.actor_id==users.c.id))
                .order_by(admin_audit.c.created_at.desc(),admin_audit.c.id).limit(size).offset((page-1)*size)).mappings().all()
        return {'items':[{**dict(x),'details':json.loads(x['details'])} for x in rows],'total':total,'page':page,'size':size}
