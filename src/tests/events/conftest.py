# Copyright (C) 2026 BIRU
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
import logging
from collections.abc import AsyncIterator
from unittest.mock import patch

import pytest
from channels.testing import WebsocketCommunicator
from django.test import override_settings

from tests.events.collaboration_helper import connected_writer

FLUSH_DELAY_SECONDS = 0.05
FLUSH_MAX_WAIT_SECONDS = 0.2
LONG_FLUSH_DELAY_SECONDS = 10


@pytest.fixture(autouse=True)
def no_old_connections_cleanup():
    with patch("channels.db.close_old_connections"):
        yield


@pytest.fixture(autouse=True)
def short_flush_delays():
    with override_settings(
        EVENTS_COLLABORATION_FLUSH_DELAY=FLUSH_DELAY_SECONDS,
        EVENTS_COLLABORATION_FLUSH_MAX_WAIT=FLUSH_MAX_WAIT_SECONDS,
    ):
        yield


@pytest.fixture
def long_flush_delays():
    with override_settings(
        EVENTS_COLLABORATION_FLUSH_DELAY=LONG_FLUSH_DELAY_SECONDS,
        EVENTS_COLLABORATION_FLUSH_MAX_WAIT=LONG_FLUSH_DELAY_SECONDS,
    ):
        yield


@pytest.fixture
def expired_permission_ttl():
    with override_settings(EVENTS_COLLABORATION_PERMISSION_TTL=0):
        yield


@pytest.fixture
def collaboration_caplog(caplog):
    logger = logging.getLogger("events.consumers.collaboration")
    logger.addHandler(caplog.handler)
    caplog.set_level(logging.INFO, logger=logger.name)
    yield caplog
    logger.removeHandler(caplog.handler)


@pytest.fixture
async def writer(story) -> AsyncIterator[WebsocketCommunicator]:
    async with connected_writer(story) as writer:
        yield writer
