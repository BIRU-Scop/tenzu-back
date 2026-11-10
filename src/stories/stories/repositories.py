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

from decimal import Decimal
from typing import Any, Final, Literal, TypedDict
from uuid import UUID

from asgiref.sync import sync_to_async
from django.contrib.postgres.aggregates import ArrayAgg
from django.contrib.postgres.fields import ArrayField
from django.db import IntegrityError, connection, transaction
from django.db.models import OuterRef, Q, QuerySet, Subquery, UUIDField, Value
from django.db.models.functions import Coalesce
from psycopg import errors as pg_errors

from base.occ import repositories as occ_repositories
from base.repositories import neighbors as neighbors_repositories
from base.repositories.neighbors import Neighbor
from projects.references import get_multiple_new_project_reference_ids
from stories.stories.models import (
    Story,
    StoryDescriptionDocument,
    StoryDescriptionUpdate,
)
from stories.tags.models import StoryTagAssignment

##########################################################
# filters and querysets
##########################################################

ASSIGNEE_IDS_ANNOTATION = ArrayAgg(
    "assignees",
    order_by="-story_assignments__created_at",
    filter=Q(assignees__isnull=False),
    default=[],
)


TAG_IDS_ANNOTATION = Coalesce(
    Subquery(
        StoryTagAssignment.objects.filter(story_id=OuterRef("pk"))
        .values("story_id")
        .annotate(ids=ArrayAgg("tag_id", order_by="-created_at"))
        .values("ids")
    ),
    Value([], output_field=ArrayField(UUIDField())),
    output_field=ArrayField(UUIDField()),
)


class StoryFilters(TypedDict, total=False):
    project_id: UUID
    workflow_id: UUID
    workflow__slug: str
    status_id: UUID
    order__gt: int
    ref__in: list[int]


StorySelectRelated = list[
    Literal[
        "created_by",
        "project",
        "workflow",
        "status",
        "project__workspace",
        "title_updated_by",
        "description_updated_by",
    ]
    | None
]


StoryOrderBy = list[
    Literal[
        "order",
        "-order",
        "status",
    ]
]


##########################################################
# create story
##########################################################


async def create_story(
    title: str,
    project_id: UUID,
    workflow_id: UUID,
    status_id: UUID,
    user_id: UUID,
    order: Decimal,
    description: str | None = None,
) -> Story:
    return await Story.objects.acreate(
        title=title,
        description=description,
        project_id=project_id,
        workflow_id=workflow_id,
        status_id=status_id,
        created_by_id=user_id,
        order=order,
    )


async def bulk_create_stories(project_id: UUID, stories: list[Story]) -> list[Story]:
    refs = await sync_to_async(get_multiple_new_project_reference_ids)(
        project_id, len(stories)
    )
    for story in stories:
        story.ref = next(refs)
    return await Story.objects.abulk_create(stories)


##########################################################
# list stories
##########################################################


def list_stories_qs(
    filters: StoryFilters = {},
    excludes: StoryFilters = {},
    order_by: StoryOrderBy = None,
    offset: int | None = None,
    limit: int | None = None,
    select_related: StorySelectRelated = [None],
) -> QuerySet[Story]:
    qs = (
        Story.objects.all()
        .filter(**filters)
        .exclude(**excludes)
        .defer("description")
        .select_related(*select_related)
    )
    if order_by is not None:
        # only replace default order_by if defined
        qs = qs.order_by(*order_by)

    if limit is not None and offset is not None:
        limit += offset

    return qs[offset:limit]


##########################################################
# get story
##########################################################


async def get_story(
    ref: int,
    filters: StoryFilters = {},
    select_related: StorySelectRelated = ["status"],
    get_assignees=False,
) -> Story:
    annotations = (
        {"assignee_ids": ASSIGNEE_IDS_ANNOTATION, "tag_ids": TAG_IDS_ANNOTATION}
        if get_assignees
        else {}
    )
    qs = (
        Story.objects.all()
        .filter(ref=ref, **filters)
        .select_related(*select_related)
        .defer("description")
        .annotate(**annotations)
    )
    return await qs.aget()


##########################################################
# update stories
##########################################################

PROTECTED_ATTRS_ON_UPDATE: Final[list[str]] = [
    "title",
    "description",
]


async def update_story(
    id: UUID, current_version: int | None = None, values: dict[str, Any] = {}
) -> bool:
    return await occ_repositories.update(
        model_class=Story,
        id=id,
        current_version=current_version,
        values=values,
        protected_attrs=PROTECTED_ATTRS_ON_UPDATE,
    )


async def bulk_update_stories(
    objs_to_update: list[Story], fields_to_update: list[str]
) -> None:
    await Story.objects.abulk_update(objs_to_update, fields_to_update)


##########################################################
# delete story
##########################################################


async def delete_story(story_id: UUID) -> int:
    qs = Story.objects.all().filter(id=story_id)
    count, _ = await qs.adelete()
    return count


##########################################################
# misc
##########################################################


async def list_story_neighbors(
    story: Story, filters: StoryFilters = {}, excludes: dict = {}
) -> Neighbor[Story]:
    qs = (
        Story.objects.all()
        .filter(**filters)
        .exclude(**excludes)
        .defer("description")
        .order_by("status", "order")
    )

    return await neighbors_repositories.get_neighbors(obj=story, model_queryset=qs)


async def list_stories_to_reorder(
    ref__in: list[int], filters: StoryFilters = {}
) -> list[Story]:
    """
    This method keeps the order of the input references.
    """
    qs = (
        Story.objects.all()
        .filter(ref__in=ref__in, **filters)
        .select_related("project")
        .defer("description")
        .annotate(assignee_ids=ASSIGNEE_IDS_ANNOTATION)
    )

    # keep ref order
    order = {ref: index for index, ref in enumerate(ref__in)}
    return sorted([s async for s in qs], key=lambda s: order[s.ref])


async def bulk_update_workflow_to_stories(
    statuses_ids: list[UUID], old_workflow_id: UUID, new_workflow_id: UUID
) -> None:
    await Story.objects.filter(
        status_id__in=statuses_ids, workflow_id=old_workflow_id
    ).aupdate(workflow_id=new_workflow_id)


##########################################################
# story description document and update log (async, consumer and import)
##########################################################


async def get_story_description_document(
    story_id: UUID,
) -> StoryDescriptionDocument | None:
    return await StoryDescriptionDocument.objects.filter(story_id=story_id).afirst()


async def bulk_create_story_description_documents(
    documents: list[StoryDescriptionDocument],
) -> list[StoryDescriptionDocument]:
    return await StoryDescriptionDocument.objects.abulk_create(documents)


async def create_story_description_update(
    story_id: UUID, update: bytes
) -> StoryDescriptionUpdate:
    return await StoryDescriptionUpdate.objects.acreate(
        story_id=story_id, update=update
    )


async def list_story_description_updates(
    story_id: UUID,
) -> list[StoryDescriptionUpdate]:
    qs = StoryDescriptionUpdate.objects.filter(story_id=story_id).order_by("id")
    return [row async for row in qs]


async def count_story_description_updates(story_id: UUID) -> int:
    return await StoryDescriptionUpdate.objects.filter(story_id=story_id).acount()


##########################################################
# story description document and updates (sync, compaction)
##########################################################


def _is_story_foreign_key_violation(error: IntegrityError) -> bool:
    return isinstance(error.__cause__, pg_errors.ForeignKeyViolation)


def get_or_create_story_description_document_for_update(
    story_id: UUID,
) -> StoryDescriptionDocument | None:
    try:
        with transaction.atomic():
            document, created = (
                StoryDescriptionDocument.objects.select_for_update().get_or_create(story_id=story_id)
            )
            if created:
                connection.check_constraints()
    except IntegrityError as e:
        if _is_story_foreign_key_violation(e):
            return None
        raise
    else:
        return document


def list_story_description_updates_sync(story_id: UUID) -> list[StoryDescriptionUpdate]:
    return list(StoryDescriptionUpdate.objects.filter(story_id=story_id).order_by("id"))


def update_story_description_document_checkpoint(
    story_id: UUID, checkpoint: bytes
) -> int:
    return StoryDescriptionDocument.objects.filter(story_id=story_id).update(
        checkpoint=checkpoint
    )


def delete_story_description_updates(ids: list[int]) -> int:
    count, _ = StoryDescriptionUpdate.objects.filter(id__in=ids).delete()
    return count
