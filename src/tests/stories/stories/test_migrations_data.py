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
import pytest

from stories.stories.migrations._data import (
    copy_descriptions_to_story_description_documents,
)
from stories.stories.models import Story, StoryDescriptionDocument
from tests.utils import factories as f

pytestmark = pytest.mark.django_db

BLOCKNOTE_PARAGRAPH = (
    '[{"id":"1","type":"paragraph","props":{"textColor":"default",'
    '"backgroundColor":"default","textAlignment":"left"},'
    '"content":[{"type":"text","text":"Hello","styles":{}}],"children":[]}]'
)


async def test_a_blocknote_description_becomes_a_checkpoint():
    story = await f.create_story(description=BLOCKNOTE_PARAGRAPH)
    await f.create_story(description=None)

    count = await copy_descriptions_to_story_description_documents(
        Story, StoryDescriptionDocument
    )

    assert (
        count,
        [
            (document.story_id, bool(document.checkpoint))
            async for document in StoryDescriptionDocument.objects.all()
        ],
    ) == (1, [(story.id, True)])
