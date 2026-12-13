"""Bounded, one-shot server scheduled sender; never changes group permissions."""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import secrets
import time
from zoneinfo import ZoneInfo

from telethon import errors, functions, types
from core import text_allowed


BRASILIA = ZoneInfo('America/Sao_Paulo')
EARLY_SECONDS, LATE_SECONDS = 10, 120
INTERVAL_SECONDS, MAX_ATTEMPTS = 0, 10_000
WAIT_ERRORS = (errors.FloodWaitError, errors.SlowModeWaitError, errors.FloodPremiumWaitError, errors.FloodTestPhoneWaitError)
CLOSED_ERRORS = (errors.ChatWriteForbiddenError, errors.ChatSendPlainForbiddenError)


@dataclass(frozen=True)
class Schedule:
    opens_at: datetime

    @property
    def starts_at(self): return self.opens_at-timedelta(seconds=EARLY_SECONDS)

    @property
    def ends_at(self): return self.opens_at+timedelta(seconds=LATE_SECONDS)


def message_id(result, request, self_id, group_id):
    found = getattr(result,'id',None)
    for update in getattr(result,'updates',[]):
        if isinstance(update,types.UpdateMessageID) and update.random_id == request.random_id:
            return update.id
        if isinstance(update,(types.UpdateNewMessage,types.UpdateNewChannelMessage)):
            message = update.message
            if (getattr(message,'sender_id',None)==self_id and getattr(message,'message',None)==request.message
                    and isinstance(message.peer_id,types.PeerChannel) and message.peer_id.channel_id==group_id):
                found=message.id
    return found


class ScheduledSender:
    def __init__(self,client,peer,group_id,self_id,message,plan,*,now=None,monotonic=time.monotonic,
                 clock_ns=time.perf_counter_ns,sleep=asyncio.sleep):
        self.client,self.peer,self.group_id,self.self_id=client,peer,group_id,self_id
        self.plan=plan
        self.request=functions.messages.SendMessageRequest(peer,message,random_id=secrets.randbits(63))
        self.now=now or (lambda:datetime.now(timezone.utc))
        self.monotonic,self.clock_ns,self.sleep=monotonic,clock_ns,sleep
        self.anchor_wall,self.anchor_mono=self.now(),self.monotonic()
        self.last_tick=self.anchor_mono
        self.cancelled=False
        self.baseline_id=0
        self.result=dict(status='prepared',attempt_count=0,refusal_count=0,attempts=[],
            action_request_ns=None,action_ack_ns=None,message_id=None,
            scheduled_open_utc=plan.opens_at.isoformat(),window_start_utc=plan.starts_at.isoformat(),
            window_end_utc=plan.ends_at.isoformat(),timezone='America/Sao_Paulo',
            interval_ms=round(INTERVAL_SECONDS*1000),max_attempts=MAX_ATTEMPTS)

    def cancel(self):
        self.cancelled=True

    def waiting_status(self):
        current=self.now()
        if self.cancelled: return 'cancelled'
        if current >= self.plan.ends_at: return 'expired'
        if not self.client.is_connected(): return 'disconnected'
        elapsed_wall=(current-self.anchor_wall).total_seconds()
        elapsed_mono=self.monotonic()-self.anchor_mono
        if abs(elapsed_wall-elapsed_mono)>2: return 'clock_changed'
        return None

    async def wait_until(self,target):
        while True:
            status=self.waiting_status()
            if status: return status
            tick=self.monotonic()
            if tick-self.last_tick>3:
                return 'suspended'
            self.last_tick=tick
            remaining=(target-self.now()).total_seconds()
            if remaining<=0: return None
            await self.sleep(min(1,remaining))

    async def preflight(self):
        snapshot=await asyncio.wait_for(self.client(functions.channels.GetChannelsRequest([self.peer])),15)
        group=next((c for c in snapshot.chats if isinstance(c,types.Channel) and c.id==self.group_id),None)
        if group is None or group.min:
            raise ValueError('Não foi possível confirmar o grupo antes do horário.')
        text_allowed(group)  # rejects an account promoted to administrator during the wait
        if getattr(group,'left',False):
            raise ValueError('Você não está mais nesse grupo.')
        member=await asyncio.wait_for(self.client(functions.channels.GetParticipantRequest(self.peer,'me')),15)
        if type(member.participant) not in (types.ChannelParticipant,types.ChannelParticipantSelf):
            raise ValueError('Sua conta deixou de ser participante comum ou recebeu uma restrição individual.')
        history=await asyncio.wait_for(self.client(functions.messages.GetHistoryRequest(self.peer,
            offset_id=0,offset_date=None,add_offset=0,limit=1,max_id=0,min_id=0,hash=0)),15)
        self.baseline_id=max((m.id for m in history.messages),default=0)

    async def run(self):
        result=self.result
        try:
            status=await self.wait_until(self.plan.starts_at-timedelta(seconds=2))
            if status:
                result['status']=status
                return result
            await self.preflight()
            self.last_tick=self.monotonic()
            status=await self.wait_until(self.plan.starts_at)
            if status:
                result['status']=status
                return result
            # One wall/monotonic pair for the whole window. No per-attempt I/O or aggregation.
            anchor_ns = self.clock_ns()
            anchor_time = self.now()
            result['status']='attempting'
            while result['attempt_count']<MAX_ATTEMPTS:
                status=self.waiting_status()
                if status:
                    result['status']=status
                    break
                start=self.monotonic()
                attempt=dict(number=result['attempt_count']+1,outcome='in_flight',
                             request_ns=self.clock_ns(),error_ns=None,ack_ns=None,error_type=None)
                result['attempt_count']+=1
                result['attempts'].append(attempt)
                result['action_request_ns']=attempt['request_ns']
                try:
                    response=await asyncio.wait_for(self.client(self.request),15)
                    ack=self.clock_ns()
                    attempt.update(outcome='accepted',ack_ns=ack)
                    result.update(status='confirmed',action_ack_ns=ack,
                        message_id=message_id(response,self.request,self.self_id,self.group_id),
                        send_to_ack_ms=(ack-attempt['request_ns'])/1e6)
                    break
                except CLOSED_ERRORS as exc:
                    attempt.update(outcome='refused_closed',error_ns=self.clock_ns(),error_type=type(exc).__name__)
                    result['refusal_count']+=1
                    result['action_request_ns']=None
                except (*WAIT_ERRORS,errors.PeerFloodError) as exc:
                    attempt.update(outcome='rate_limited',error_ns=self.clock_ns(),error_type=type(exc).__name__)
                    result.update(status='rate_limited',error_type=type(exc).__name__,
                                  flood_wait_seconds=getattr(exc,'seconds',None))
                    break
                except asyncio.CancelledError:
                    attempt.update(outcome='unknown',error_ns=self.clock_ns(),error_type='CancelledError')
                    result.update(status='uncertain',error_type='CancelledError')
                    raise
                except Exception as exc:
                    attempt.update(outcome='unknown',error_ns=self.clock_ns(),error_type=type(exc).__name__)
                    result.update(status='uncertain',error_type=type(exc).__name__)
                    break
                # Wait only after an explicit refusal; never after accepted/unknown/rate limit.
                remaining=max(0,INTERVAL_SECONDS-(self.monotonic()-start))
                if remaining:
                    await self.sleep(remaining)
            else:
                result['status']='attempt_limit'
        except asyncio.CancelledError:
            if result['status']!='uncertain': result['status']='cancelled'
            raise
        except (*WAIT_ERRORS,errors.PeerFloodError) as exc:
            result.update(status='rate_limited',error_type=type(exc).__name__,flood_wait_seconds=getattr(exc,'seconds',None))
        except Exception as exc:
            result.update(status='failed_preflight',error_type=type(exc).__name__)
        finally:
            if result['attempts']:
                elapsed = (result['attempts'][0]['request_ns'] - anchor_ns) / 1e6
                result['first_offset_ms'] = round((anchor_time-self.plan.opens_at).total_seconds()*1000 + elapsed, 6)
                result['window_delay_ms'] = round((anchor_time-self.plan.starts_at).total_seconds()*1000 + elapsed, 6)
        return result
