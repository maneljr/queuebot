"""RAM-only benchmark coordinator; no Telegram, database or filesystem dependency."""
import asyncio
from collections import Counter
from dataclasses import asdict, dataclass, field
import time
import uuid


STRATEGIES = ('reactive', 'active_limited', 'hybrid')


@dataclass
class Limits:
    interval_ms: int = 2000
    max_polls: int = 5
    deadline_ms: int = 10000
    api_timeout_ms: int = 15000
    event_capacity: int = 256
    observation_grace_ms: int = 0

    def validate(self):
        if not (100 <= self.interval_ms <= 60000 and 1 <= self.max_polls <= 100
                and 100 <= self.deadline_ms <= 120000
                and 100 <= self.api_timeout_ms <= 120000
                and 8 <= self.event_capacity <= 10000
                and 0 <= self.observation_grace_ms <= 5000):
            raise ValueError('Limites invalidos; intervalo minimo local de 100 ms, sem garantia contra FloodWait.')


@dataclass
class Trial:
    run_id: str
    block_id: int
    strategy: str
    warmup: bool = False
    trial_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    schema_version: int = 1
    variant: str = 'read-only-polling'
    group_alias: str = 'controlled-group'
    status: str = 'PREPARING'
    stop_reason: str | None = None
    detection_source: str | None = None
    admin_request_ns: int | None = None
    admin_ack_ns: int | None = None
    admin_error_ns: int | None = None
    participant_observed_ns: int | None = None
    first_event_observed_ns: int | None = None
    first_poll_observed_ns: int | None = None
    message_seen_admin_ns: int | None = None
    sender_enter_ns: int | None = None
    sender_queued_ns: int | None = None
    sender_response_ns: int | None = None
    sender_calls: int | None = None
    action_decision_ns: int | None = None
    action_request_ns: int | None = None
    action_ack_ns: int | None = None
    action_error_ns: int | None = None
    deadline_ns: int | None = None
    poll_count: int = 0
    app_action_count: int = 0
    known_retry_count: int = 0
    duplicate_candidate_count: int = 0
    message_id: int | None = None
    duplicate_message_count: int | None = None
    reconciliation_status: str | None = None
    flood_wait_seconds: int | None = None
    error_type: str | None = None
    sanitized_error: str | None = None
    telemetry_overflow_count: int = 0
    calls: dict = field(default_factory=dict)
    events: list = field(default_factory=list)

    def record(self):
        value = asdict(self)
        value.pop('events')
        return value


class RateLimited(Exception):
    def __init__(self, seconds, operation, session):
        super().__init__('Telegram rate limit')
        self.seconds, self.operation, self.session = int(seconds), operation, session


class BudgetExceeded(Exception):
    pass


class Coordinator:
    """One event loop: claim has no await; all winners share the same sender."""
    def __init__(self, trial, adapter, limits=None, clock=time.perf_counter_ns, sleep=asyncio.sleep):
        self.trial, self.adapter = trial, adapter
        self.limits = limits or Limits()
        self.limits.validate()
        self.clock, self.sleep = clock, sleep
        self.done = asyncio.Event()
        self.observations_complete = asyncio.Event()
        self.send_task = None
        self.poll_task = None

    def event(self, kind, at=None, **fields):
        t = self.trial
        if len(t.events) >= self.limits.event_capacity:
            t.telemetry_overflow_count += 1
            return
        t.events.append(dict(trial_id=t.trial_id, kind=kind,
                             at_ns=self.clock() if at is None else at, **fields))

    def finish(self, status, reason=None):
        self.trial.status, self.trial.stop_reason = status, reason
        self.done.set()

    def fail(self, exc, operation):
        t = self.trial
        t.error_type = type(exc).__name__
        t.sanitized_error = type(exc).__name__  # never serialize RPC text
        if isinstance(exc, RateLimited):
            t.flood_wait_seconds = exc.seconds
            self.event('rate_limited', operation=exc.operation,
                       session=exc.session, seconds=exc.seconds, poll_count=t.poll_count)
            self.finish('RATE_LIMITED', operation)
        elif t.action_request_ns is not None and t.action_ack_ns is None:
            self.finish('UNKNOWN_OUTCOME', operation)
        else:
            self.finish('ERROR', operation)

    def candidate(self, source, observed_ns, eligible, generation=None):
        t = self.trial
        self.event('candidate', observed_ns, source=source, eligible=eligible)
        if generation != t.trial_id:
            self.event('stale_generation', source=source)
            return False
        if not eligible or t.admin_request_ns is None or observed_ns < t.admin_request_ns:
            return False
        field = 'first_event_observed_ns' if source == 'event' else 'first_poll_observed_ns'
        if getattr(t, field) is None and observed_ns < t.deadline_ns:
            setattr(t, field, observed_ns)
        if t.first_event_observed_ns is not None and t.first_poll_observed_ns is not None:
            self.observations_complete.set()
        if source == 'event' and t.strategy == 'active_limited':
            return False  # observe the event without changing the active strategy
        if t.status != 'ARMED':
            t.duplicate_candidate_count += 1
            return False
        now = self.clock()
        if observed_ns >= t.deadline_ns or now >= t.deadline_ns:
            self.finish('TIMEOUT', 'deadline_before_claim')
            return False
        # Exclusive claim, before task creation or any suspension.
        t.status = 'CLAIMED'
        t.participant_observed_ns = observed_ns
        t.action_decision_ns = self.clock()
        t.detection_source = source
        self.send_task = asyncio.create_task(self.send())
        return True

    async def send(self):
        t = self.trial
        # This task may only run after the admin failed or deadline expired.
        if self.done.is_set() or self.clock() >= t.deadline_ns:
            if not self.done.is_set():
                self.finish('TIMEOUT', 'deadline_before_send')
            return
        t.status = 'ACTION_IN_FLIGHT'
        t.app_action_count += 1
        try:
            # adapter captures T3/T4 immediately around its final Telethon call.
            await asyncio.wait_for(self.adapter.send(t, self.clock), self.limits.api_timeout_ms / 1000)
            if t.action_ack_ns is None:
                raise RuntimeError('Adapter returned without ack')
            if t.admin_error_ns is not None or t.flood_wait_seconds is not None:
                self.finish('RATE_LIMITED' if t.flood_wait_seconds is not None else 'ERROR', 'concurrent_failure')
            else:
                self.finish('SUCCESS')
        except asyncio.CancelledError:
            if t.action_request_ns is not None and t.action_ack_ns is None:
                self.finish('UNKNOWN_OUTCOME', 'action_cancelled')
            raise
        except Exception as exc:
            t.action_error_ns = self.clock()
            if isinstance(exc, TimeoutError) and t.action_request_ns is None:
                self.finish('TIMEOUT', 'deadline_before_send')
            else:
                self.fail(exc, 'action')

    def polling_enabled(self):
        t = self.trial
        if t.status == 'ARMED':
            return True
        return bool(t.strategy == 'hybrid' and self.limits.observation_grace_ms
                    and t.action_decision_ns is not None
                    and t.status in ('CLAIMED', 'ACTION_IN_FLIGHT', 'SUCCESS')
                    and not self.observations_complete.is_set()
                    and self.clock() < min(t.deadline_ns, t.action_decision_ns
                                          + self.limits.observation_grace_ms * 1_000_000))

    async def poll(self):
        t = self.trial
        while self.polling_enabled() and t.poll_count < self.limits.max_polls:
            if t.deadline_ns is not None and self.clock() >= t.deadline_ns:
                break
            start = self.clock()
            t.poll_count += 1
            try:
                observed, eligible = await asyncio.wait_for(
                    self.adapter.read_condition(), self.limits.api_timeout_ms / 1000)
                self.event('poll', start, end_ns=observed, eligible=eligible)
                self.candidate('poll', observed, eligible, t.trial_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.event('poll_error', start, end_ns=self.clock())
                self.fail(exc, 'poll')
                return
            if not self.polling_enabled():
                return
            # No overlapping requests; interval is start-to-start minimum.
            pause = max(0, (start + self.limits.interval_ms * 1_000_000 - self.clock()) / 1e9)
            await self.sleep(pause)
        if t.status == 'ARMED':
            self.event('poll_stopped', reason='budget_or_deadline')
            if t.strategy == 'active_limited':
                self.finish('TIMEOUT', 'poll_budget_or_deadline')

    async def open(self):
        t = self.trial
        try:
            # adapter captures T0 and deadline before the actual API invocation.
            await asyncio.wait_for(self.adapter.open(t, self.clock, self.limits.deadline_ms),
                                   self.limits.api_timeout_ms / 1000)
        except asyncio.CancelledError:
            t.admin_error_ns = self.clock()
            raise
        except Exception as exc:
            t.admin_error_ns = self.clock()
            self.fail(exc, 'admin_open')

    async def run(self, delay_ms):
        t = self.trial
        t.status = 'ARMED'
        self.adapter.arm(self)
        opening = None
        try:
            if t.strategy in ('active_limited', 'hybrid'):
                self.poll_task = asyncio.create_task(self.poll())
            # polling begins at arm; pre-T0 observations cannot claim.
            try:
                await asyncio.wait_for(self.done.wait(), delay_ms / 1000)
            except asyncio.TimeoutError:
                pass
            if not self.done.is_set():
                opening = asyncio.create_task(self.open())
                # Open task sets T0 without an intervening network operation.
                while t.deadline_ns is None and not opening.done():
                    await asyncio.sleep(0)
                if not self.done.is_set():
                    remaining = max(0, (t.deadline_ns - self.clock()) / 1e9) if t.deadline_ns else 0
                    try:
                        await asyncio.wait_for(self.done.wait(), remaining)
                    except asyncio.TimeoutError:
                        if t.action_request_ns is None:
                            self.finish('TIMEOUT', 'participant_deadline')
                        # If a send is in flight, await its API bound and retain late ack.
                if opening:
                    await opening
                if self.send_task:
                    await asyncio.shield(self.send_task)
                if not self.done.is_set():
                    self.finish('TIMEOUT', 'participant_deadline')
                if t.strategy == 'hybrid' and self.limits.observation_grace_ms and t.action_decision_ns:
                    remaining = max(0, (min(t.deadline_ns, t.action_decision_ns
                        + self.limits.observation_grace_ms * 1_000_000) - self.clock()) / 1e9)
                    try:
                        await asyncio.wait_for(self.observations_complete.wait(), remaining)
                    except asyncio.TimeoutError:
                        pass  # missing loser observation stays null, never fabricated
                if self.limits.observation_grace_ms and hasattr(self.adapter, 'wait_observers'):
                    await self.adapter.wait_observers()
        except asyncio.CancelledError:
            if opening:
                opening.cancel()
                await asyncio.gather(opening, return_exceptions=True)
            # Do not cancel a possibly accepted action on normal interruption.
            if self.send_task:
                await asyncio.shield(self.send_task)
            if t.status not in ('SUCCESS', 'UNKNOWN_OUTCOME', 'RATE_LIMITED'):
                self.finish('CANCELLED', 'interrupted')
            raise
        finally:
            self.adapter.disarm(self)
            if self.poll_task:
                self.poll_task.cancel()
                await asyncio.gather(self.poll_task, return_exceptions=True)
        return t


DELTAS = {
    'event_detection_ms': ('admin_request_ns', 'first_event_observed_ns'),
    'poll_detection_ms': ('admin_request_ns', 'first_poll_observed_ns'),
    'poll_minus_event_ms': ('first_event_observed_ns', 'first_poll_observed_ns'),
    'message_seen_ms': ('action_request_ns', 'message_seen_admin_ns'),
    'admin_seen_minus_ack_ms': ('action_ack_ns', 'message_seen_admin_ns'),
    'request_to_sender_ms': ('action_request_ns', 'sender_enter_ns'),
    'serialization_enqueue_ms': ('sender_enter_ns', 'sender_queued_ns'),
    'queued_to_response_ms': ('sender_queued_ns', 'sender_response_ns'),
    'admin_rtt_ms': ('admin_request_ns', 'admin_ack_ns'),
    'detection_ms': ('admin_request_ns', 'participant_observed_ns'),
    'observation_minus_admin_ack_ms': ('admin_ack_ns', 'participant_observed_ns'),
    'validation_ms': ('participant_observed_ns', 'action_decision_ns'),
    'preparation_ms': ('action_decision_ns', 'action_request_ns'),
    'action_rpc_ms': ('action_request_ns', 'action_ack_ns'),
    'reaction_ms': ('admin_request_ns', 'action_request_ns'),
    'completion_ms': ('admin_request_ns', 'action_ack_ns'),
    'local_ms': ('participant_observed_ns', 'action_request_ns'),
}


def deltas(record):
    return {name: ((int(record[b]) - int(record[a])) / 1e6
                   if record.get(a) is not None and record.get(b) is not None else None)
            for name, (a, b) in DELTAS.items()}
