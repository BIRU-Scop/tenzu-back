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


from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection

from stories.stories.models import (
    Story,
    StoryDescriptionDocument,
    StoryDescriptionUpdate,
)
from stories.stories.tasks import compact_story_description_document
from tests.utils import factories as f
from tests.utils.yjs import make_text_updates, read_text

pytestmark = pytest.mark.django_db

HELLO_UPDATE, WORLD_UPDATE = make_text_updates("Hello", " world")


def read_checkpoint(story: Story) -> str:
    return read_text(StoryDescriptionDocument.objects.get(story=story).checkpoint)


##########################################################
# compact_story_description_document
##########################################################


def test_folds_the_updates_into_the_checkpoint():
    story = f.StoryFactory.create()
    f.StoryDescriptionDocumentFactory.create(story=story, checkpoint=HELLO_UPDATE)
    f.StoryDescriptionUpdateFactory.create(story=story, update=WORLD_UPDATE)

    count = compact_story_description_document(story_id=story.b64id)

    assert (
        count,
        read_checkpoint(story),
        StoryDescriptionUpdate.objects.filter(story=story).count(),
    ) == (1, "Hello world", 0)


def test_creates_the_checkpoint_when_the_story_has_none():
    story = f.StoryFactory.create()
    f.StoryDescriptionUpdateFactory.create(story=story, update=HELLO_UPDATE)
    f.StoryDescriptionUpdateFactory.create(story=story, update=WORLD_UPDATE)

    compact_story_description_document(story_id=story.b64id)

    assert read_checkpoint(story) == "Hello world"


def test_changes_nothing_when_no_updates():
    story = f.StoryFactory.create()
    f.StoryDescriptionDocumentFactory.create(story=story, checkpoint=HELLO_UPDATE)

    count = compact_story_description_document(story_id=story.b64id)

    assert (count, read_checkpoint(story)) == (0, "Hello")


@pytest.mark.django_db(transaction=True)
def test_does_nothing_for_a_deleted_story():
    story = f.StoryFactory.create()
    story_id = story.b64id
    story.delete()

    assert compact_story_description_document(story_id=story_id) == 0


@pytest.mark.django_db(transaction=True)
def test_concurrent_runs_compact_the_update_once():
    story = f.StoryFactory.create()
    f.StoryDescriptionUpdateFactory.create(story=story, update=HELLO_UPDATE)
    f.StoryDescriptionUpdateFactory.create(story=story, update=WORLD_UPDATE)

    def run() -> int:
        try:
            return compact_story_description_document(story_id=story.b64id)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        counts = sorted(executor.map(lambda _: run(), range(2)))

    assert counts == [0, 2]
