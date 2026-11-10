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

import itertools
import logging
from collections.abc import AsyncIterator

from django.db.models import Model
from pycrdt import Doc

from commons.utils.iterators import abatched
from stories.stories.services.blocknote import (
    BlockNoteConverter,
    BlockNoteScriptError,
)

logger = logging.getLogger(__name__)

BULK_SIZE = 500


async def convert_story_descriptions(
    StoryModel: type[Model],
) -> AsyncIterator[tuple[str, bytes]]:
    async with BlockNoteConverter() as converter:
        stories_to_process = (
            StoryModel.objects.exclude(description__isnull=True)
            .exclude(description="")
            .only("id", "description")
        )
        total = await stories_to_process.acount()
        print(f"\nStarting conversion of {total} story descriptions...")
        processed_count = 0
        async for story in stories_to_process:
            if processed_count % 100 == 0:
                print(f"Progress: {processed_count}/{total}")
            processed_count += 1
            try:
                story_id, binary_data, _ = await converter.convert(
                    {"id": str(story.id), "content": story.description}
                )
            except BlockNoteScriptError:
                logger.error(f"Error or empty content for story with ID: {story.id}")
                continue
            yield story_id, binary_data
        print(f"Progress: {processed_count}/{total}")


async def migrate_story_in_batches(StoryModel: type[Model]):
    async for batch in abatched(convert_story_descriptions(StoryModel), BULK_SIZE):
        await StoryModel.objects.abulk_update(
            [
                StoryModel(id=story_id, description_binary=binary_data)
                for story_id, binary_data in batch
            ],
            ["description_binary"],
            batch_size=BULK_SIZE,
        )


async def copy_descriptions_to_story_description_documents(
    StoryModel: type[Model], StoryDescriptionDocumentModel: type[Model]
) -> int:
    count = 0
    async for batch in abatched(convert_story_descriptions(StoryModel), BULK_SIZE):
        await StoryDescriptionDocumentModel.objects.abulk_create(
            [
                StoryDescriptionDocumentModel(story_id=story_id, checkpoint=binary_data)
                for story_id, binary_data in batch
            ]
        )
        count += len(batch)
    return count


def copy_description_binary_to_story_description_document(
    StoryModel: type[Model], StoryDescriptionDocumentModel: type[Model]
) -> int:
    stories = (
        StoryModel.objects.exclude(description_binary=None)
        .exclude(description_binary=b"")
        .values_list("id", "description_binary")
        .iterator(chunk_size=BULK_SIZE)
    )
    count = 0
    for batch in itertools.batched(stories, BULK_SIZE):
        documents = StoryDescriptionDocumentModel.objects.bulk_create(
            [
                StoryDescriptionDocumentModel(story_id=story_id, checkpoint=checkpoint)
                for story_id, checkpoint in batch
            ]
        )
        count += len(documents)
    return count


def copy_story_description_document_to_description_binary(
    StoryModel: type[Model],
    StoryDescriptionDocumentModel: type[Model],
    StoryDescriptionUpdateModel: type[Model],
) -> int:
    documents = StoryDescriptionDocumentModel.objects.values_list(
        "story_id", "checkpoint"
    ).iterator(chunk_size=BULK_SIZE)
    count = 0
    for story_id, checkpoint in documents:
        updates = list(
            StoryDescriptionUpdateModel.objects.filter(story_id=story_id)
            .order_by("id")
            .values_list("update", flat=True)
        )
        doc = Doc()
        doc.apply_update(checkpoint)
        for update in updates:
            doc.apply_update(update)
        StoryModel.objects.filter(id=story_id).update(
            description_binary=doc.get_update()
        )
        count += 1
    return count
