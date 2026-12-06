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
from django.conf import settings
from django.db import DatabaseError
from procrastinate import RetryStrategy
from procrastinate.contrib.django import app

from commons.utils.uuid import decode_b64str_to_uuid
from stories.stories import services as stories_services


@app.task(
    retry=RetryStrategy(
        max_attempts=settings.EVENTS_COLLABORATION_COMPACTION_RETRY_MAX_ATTEMPTS,
        retry_exceptions={DatabaseError},
    )
)
def compact_story_description_document(story_id: str) -> int:
    return stories_services.compact_story_description_document(
        story_id=decode_b64str_to_uuid(story_id)
    )
