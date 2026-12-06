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

from django.conf import settings
from django.db import DatabaseError

from events.update_buffer import UpdateBuffer
from tests.utils.yjs import HELLO_UPDATE, WORLD_UPDATE, make_text_updates, read_text


class RecordingWrite:
    """The write of an UpdateBuffer: records the updates, fails as many times as asked."""

    def __init__(self, failures: int = 0) -> None:
        self.failures = failures
        self.texts: list[str] = []

    async def __call__(self, update: bytes) -> None:
        if self.failures:
            self.failures -= 1
            raise DatabaseError()
        self.texts.append(read_text(update))


def make_update_buffer(write: RecordingWrite) -> UpdateBuffer:
    update_buffer = UpdateBuffer(name="story", write=write)
    update_buffer.add(HELLO_UPDATE)
    update_buffer.add(WORLD_UPDATE)
    update_buffer.cancel_scheduled_flush()
    return update_buffer


async def test_flush_writes_one_update_reading_hello_world():
    write = RecordingWrite()
    update_buffer = make_update_buffer(write)

    await update_buffer.flush()

    assert write.texts == ["Hello world"]


async def test_flush_returns_false_when_write_fails_with_database_error():
    update_buffer = make_update_buffer(RecordingWrite(failures=1))

    assert not await update_buffer.flush()


async def test_flush_writes_the_updates_of_a_failed_flush():
    write = RecordingWrite(failures=1)
    update_buffer = make_update_buffer(write)
    await update_buffer.flush()

    await update_buffer.flush()

    assert write.texts == ["Hello world"]


async def test_add_writes_the_update_after_the_flush_delay():
    write = RecordingWrite()
    update_buffer = UpdateBuffer(name="story", write=write)

    update_buffer.add(HELLO_UPDATE)
    await asyncio.sleep(4 * settings.EVENTS_COLLABORATION_FLUSH_DELAY)

    assert write.texts == ["Hello"]


async def test_add_writes_within_the_flush_max_wait_when_updates_keep_coming():
    write = RecordingWrite()
    update_buffer = UpdateBuffer(name="story", write=write)
    update_interval = settings.EVENTS_COLLABORATION_FLUSH_DELAY / 2
    update_count = int(
        2 * settings.EVENTS_COLLABORATION_FLUSH_MAX_WAIT / update_interval
    )

    for update in make_text_updates(*(["x"] * update_count)):
        update_buffer.add(update)
        await asyncio.sleep(update_interval)
    update_buffer.cancel_scheduled_flush()

    assert write.texts != []
