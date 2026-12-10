"""Durable Telegram pauses, written only after the rejected call."""
import asyncio
from telethon import errors

WAIT_ERRORS = (errors.FloodWaitError, errors.SlowModeWaitError,
               errors.FloodPremiumWaitError, errors.FloodTestPhoneWaitError, errors.PeerFloodError)


class ProtectedTelegramClient:
    def __init__(self, client, db, telegram_id):
        self.client, self.db, self.telegram_id = client, db, telegram_id
        self.hold = None

    def __getattr__(self, name):
        return getattr(self.client, name)

    async def save_hold(self):
        if self.hold:
            await asyncio.to_thread(self.db.save_telegram_hold, self.telegram_id, *self.hold)

    async def guarded(self, call):
        try:
            return await call
        except WAIT_ERRORS as exc:
            self.hold = (type(exc).__name__, getattr(exc, 'seconds', None))
            try:
                await self.save_hold()
            except Exception:
                pass  # Runner retries persistence; no further send is allowed while unsaved.
            raise

    async def __call__(self, request):
        return await self.guarded(self.client(request))

    async def get_entity(self, peer):
        return await self.guarded(self.client.get_entity(peer))
