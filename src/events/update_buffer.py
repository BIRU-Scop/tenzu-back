# Copyright (C) 2024-2026 BIRU
#
# This file is part of Tenzu.
#
# Tenzu is free software: you can redistribute it and/or modify it
# under the terms of the GNU Affero General Public License as published
# by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
# See the GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.
#
# You can contact BIRU at ask@biru.sh
import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import NamedTuple

from django.conf import settings
from django.db import DatabaseError
from pycrdt import merge_updates

collaboration_logger = logging.getLogger("events.consumers.collaboration")


class PendingUpdate(NamedTuple):
    received_at: float
    update: bytes


class UpdateBuffer:
    def __init__(self, name: str, write: Callable[[bytes], Awaitable[None]]) -> None:
        self._name = name
        self._write = write
        self._pending_updates: list[PendingUpdate] = []
        self._flush_task: asyncio.Task | None = None
        self._flush_lock = asyncio.Lock()

    def add(self, update: bytes) -> None:
        self._pending_updates.append(PendingUpdate(time.monotonic(), update))
        self.cancel_scheduled_flush()
        pending_for = time.monotonic() - self._pending_updates[0].received_at
        delay = min(
            settings.EVENTS_COLLABORATION_FLUSH_DELAY,
            max(0.0, settings.EVENTS_COLLABORATION_FLUSH_MAX_WAIT - pending_for),
        )
        self._flush_task = asyncio.create_task(self.flush_after(delay))

    async def flush_after(self, delay: float) -> None:
        await asyncio.sleep(delay)
        await self.flush()

    async def flush(self) -> bool:
        async with self._flush_lock:
            if not self._pending_updates:
                return True
            pending, self._pending_updates = self._pending_updates, []
            try:
                await self._write(
                    merge_updates(
                        *(pending_update.update for pending_update in pending)
                    )
                )
            except DatabaseError as e:
                self._pending_updates = pending + self._pending_updates
                pending_for = time.monotonic() - pending[0].received_at
                collaboration_logger.warning(
                    f"Flush failed ({type(e).__name__}) {self._name}:"
                    f" an update is pending for {pending_for:.0f}s"
                )
                return False
            return True

    def cancel_scheduled_flush(self) -> None:
        if self._flush_task is not None and not self._flush_lock.locked():
            self._flush_task.cancel()
            self._flush_task = None
