# -*- coding: utf-8 -*-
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

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, PositiveFloat, PositiveInt


class PubSubBackendChoices(Enum):
    MEMORY = "channels.layers.InMemoryChannelLayer"
    REDIS = "channels_redis.pubsub.RedisPubSubChannelLayer"


class EventsSettings(BaseModel):
    PUBSUB_BACKEND: PubSubBackendChoices = PubSubBackendChoices.REDIS

    # Settings for PubSubBackendChoices.MEMORY
    # -- none --

    # Settings for PubSubBackendChoices.REDIS
    REDIS_HOST: str = "tenzu-redis"
    REDIS_PORT: int = 6379
    REDIS_USERNAME: str = ""
    REDIS_PASSWORD: str = ""
    REDIS_DATABASE: int = 0
    REDIS_OPTIONS: dict[str, str | int] = Field(default_factory=dict)
    REDIS_CHANNEL_OPTIONS: dict[str, Any] = Field(default_factory=dict)
    # Settings for the collaboration consumer
    COLLABORATION_FLUSH_DELAY: PositiveFloat = 1
    COLLABORATION_FLUSH_MAX_WAIT: PositiveFloat = 5
    COLLABORATION_FLUSH_RETRIES: PositiveInt = 3
    COLLABORATION_FLUSH_RETRY_DELAY_SECONDS: PositiveInt = 1
    COLLABORATION_PERMISSION_TTL: PositiveInt = 30
    COLLABORATION_COMPACTION_THRESHOLD: PositiveInt = 100
    COLLABORATION_COMPACTION_RETRY_MAX_ATTEMPTS: PositiveInt = 3
    COLLABORATION_SIGNIN_TIMEOUT: PositiveFloat = 10
    COLLABORATION_SIGNIN_MAX_PENDING_MESSAGES: PositiveInt = 16
