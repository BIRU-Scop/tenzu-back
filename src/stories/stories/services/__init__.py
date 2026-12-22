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

from typing import Any
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from procrastinate.exceptions import AlreadyEnqueued
from pycrdt import Doc

from base.repositories.neighbors import Neighbor
from comments import services as comments_services
from commons.utils.async_func import (
    transaction_atomic_async,
    transaction_on_commit_async,
)
from commons.utils.ordering import DEFAULT_ORDER_OFFSET, calculate_offset
from ninja_jwt.utils import aware_utcnow
from projects.projects.models import Project
from stories.stories import events as stories_events
from stories.stories import notifications as stories_notifications
from stories.stories import repositories as stories_repositories
from stories.stories.models import Story, StoryDescriptionUpdate
from stories.stories.repositories import (
    ASSIGNEE_IDS_ANNOTATION,
    TAG_IDS_ANNOTATION,
    _is_story_foreign_key_violation,
)
from stories.stories.serializers import (
    ReorderStoriesSerializer,
    StoryDetailSerializer,
    StorySummarySerializer,
)
from stories.stories.services import exceptions as ex
from users.models import User
from workflows import repositories as workflows_repositories
from workflows.models import Workflow, WorkflowStatus

##########################################################
# create story
##########################################################


async def create_story(
    project: Project,
    workflow: Workflow,
    status_id: UUID,
    user: User,
    title: str,
) -> StoryDetailSerializer:
    # Validate data
    try:
        workflow_status = await workflows_repositories.get_workflow_status(
            status_id=status_id, filters={"workflow_id": workflow.id}
        )
    except WorkflowStatus.DoesNotExist as e:
        raise ex.InvalidStatusError("The provided status is not valid.") from e

    latest_story_order = await get_latest_story_order(workflow_status.id)
    order = DEFAULT_ORDER_OFFSET + (latest_story_order if latest_story_order else 0)

    # Create story
    story = await stories_repositories.create_story(
        title=title,
        project_id=project.id,
        workflow_id=workflow.id,
        status_id=workflow_status.id,
        user_id=user.id,
        order=order,
    )

    # Get detailed story
    detailed_story = await get_story_detail(
        project_id=project.id, ref=story.ref, new_story=True
    )

    # Emit event
    await stories_events.emit_event_when_story_is_created(
        project=project, story=detailed_story
    )

    return detailed_story


##########################################################
# list stories
##########################################################


async def list_stories_for_workflow(
    workflow_id: UUID,
    offset: int | None = None,
    limit: int | None = None,
    order_by: list | None = None,
) -> list[StorySummarySerializer]:
    if order_by is None:
        order_by = ["order"]
    keys = [
        "ref",
        "title",
        "workflow_id",
        "project_id",
        "status_id",
        "version",
        "blocked",
        "modified_at",
    ]
    annotations = {
        "assignee_ids": ASSIGNEE_IDS_ANNOTATION,
        "tag_ids": TAG_IDS_ANNOTATION,
    }
    qs: QuerySet[Story, dict] = stories_repositories.list_stories_qs(
        filters={"workflow_id": workflow_id},
        offset=offset,
        limit=limit,
        order_by=order_by,
    ).values(*keys, **annotations)

    return [
        StorySummarySerializer(
            **{key: value for key, value in story_dict.items()},
        )
        async for story_dict in qs
    ]


##########################################################
# get story
##########################################################


async def get_story(project_id: UUID, ref: int, get_assignees=False) -> Story:
    return await stories_repositories.get_story(
        ref=ref,
        filters={"project_id": project_id},
        select_related=["project", "project__workspace", "workflow", "created_by"],
        get_assignees=get_assignees,
    )


async def get_story_detail(
    project_id: UUID,
    ref: int,
    neighbors: Neighbor[Story] | None = None,
    new_story=False,
) -> StoryDetailSerializer:
    story = await stories_repositories.get_story(
        ref=ref,
        filters={"project_id": project_id},
        select_related=[
            "created_by",
            "project",
            "workflow",
            "status",
            "project__workspace",
            "title_updated_by",
        ],
        get_assignees=True,
    )

    if not neighbors:
        neighbors = await stories_repositories.list_story_neighbors(
            story=story, filters={"workflow_id": story.workflow_id}
        )

    total_not_deleted_comments = (
        0 if new_story else await comments_services.get_comments_count(story)
    )
    return StoryDetailSerializer(
        ref=story.ref,
        title=story.title,
        status_id=story.status_id,
        status=story.status,
        workflow_id=story.workflow_id,
        project_id=story.project_id,
        workflow=story.workflow,
        created_by=story.created_by,
        created_at=story.created_at,
        modified_at=story.modified_at,
        version=story.version,
        assignee_ids=story.assignee_ids,
        tag_ids=story.tag_ids,
        prev=neighbors.prev,
        next=neighbors.next,
        title_updated_by=story.title_updated_by,
        title_updated_at=story.title_updated_at,
        total_comments=total_not_deleted_comments,
        blocked=story.blocked,
        blocked_reason=story.blocked_reason,
    )


async def get_latest_story_order(status_id: UUID) -> int:
    return (
        await stories_repositories.list_stories_qs(
            filters={"status_id": status_id}, order_by=["-order"]
        )
        .values_list("order", flat=True)
        .afirst()
    )


##########################################################
# update stories
##########################################################


async def update_story(
    story: Story,
    current_version: int,
    updated_by: User,
    values: dict[str, Any] = {},
) -> StoryDetailSerializer:
    # Values to update
    update_values = await _validate_and_process_values_to_update(
        story=story, updated_by=updated_by, values=values
    )

    # Old neighbors
    old_neighbors = None
    if update_values.get("workflow", None):
        old_neighbors = await stories_repositories.list_story_neighbors(
            story=story, filters={"workflow_id": story.workflow_id}
        )

    # Update story
    if not await stories_repositories.update_story(
        story_id=story.id,
        current_version=current_version,
        values=update_values,
    ):
        raise ex.UpdatingStoryWithWrongVersionError(
            "Updating a story with the wrong version."
        )

    # Get detailed story
    detailed_story = await get_story_detail(
        project_id=story.project_id, ref=story.ref, neighbors=old_neighbors
    )

    # Emit event
    await stories_events.emit_event_when_story_is_updated(
        project=story.project,
        story=detailed_story,
        updates_attrs=[*update_values],
    )

    # Emit notifications
    if "workflow" in update_values:
        await stories_notifications.notify_when_story_workflow_change(
            story=story,
            workflow=update_values["workflow"].name,
            status=update_values["status"].name,
            emitted_by=updated_by,
        )
    elif "status" in update_values:
        await stories_notifications.notify_when_story_status_change(
            story=story,
            status=update_values["status"].name,
            emitted_by=updated_by,
        )

    return detailed_story


async def _validate_and_process_values_to_update(
    story: Story, updated_by: User, values: dict[str, Any]
) -> dict[str, Any]:
    output = values.copy()
    if "title" in output:
        output.update(
            title_updated_by=updated_by,
            title_updated_at=aware_utcnow(),
        )

    workflow_id = output.pop("workflow_id", None)
    if status_id := output.pop("status_id", None):
        if workflow_id:
            raise ex.InvalidStatusError(
                "Can't set workflow_id and status_id at the same time."
            )
        try:
            status = await workflows_repositories.get_workflow_status(
                status_id=status_id, filters={"workflow_id": story.workflow_id}
            )
        except WorkflowStatus.DoesNotExist as e:
            raise ex.InvalidStatusError("The provided status is not valid.") from e

        if status.id != story.status_id:
            output.update(
                status=status, order=await _calculate_next_order(status_id=status.id)
            )

    elif workflow_id:
        try:
            workflow = await workflows_repositories.get_workflow(
                filters={"project_id": story.project_id, "id": workflow_id},
                prefetch_related=["statuses"],
            )
        except Workflow.DoesNotExist as e:
            raise ex.InvalidWorkflowError("The provided workflow is not valid.") from e

        if workflow.id != story.workflow_id:
            statuses = list(workflow.statuses.all())  # no query because of prefetch
            if not statuses:
                raise ex.WorkflowHasNotStatusesError(
                    "The provided workflow hasn't any statuses."
                )
            else:
                first_status = statuses[0]

            output.update(
                workflow=workflow,
                status=first_status,
                order=await _calculate_next_order(status_id=first_status.id),
            )

    return output


##########################################################
# update reorder stories
##########################################################


async def _calculate_offset(
    total_stories_to_reorder: int,
    target_status: WorkflowStatus,
    reorder_place: str | None = None,
    reorder_reference_story: Story | None = None,
    reordered_stories_ref: list[int] = None,
) -> tuple[int, int]:
    total_slots = total_stories_to_reorder + 1

    if not reorder_reference_story:
        latest_story_order = await get_latest_story_order(target_status.id)

        if latest_story_order:
            pre_order = latest_story_order
        else:
            pre_order = 0
        post_order = pre_order + (DEFAULT_ORDER_OFFSET * total_slots)
        offset = (post_order - pre_order) // total_slots
        return offset, pre_order

    neighbors = await stories_repositories.list_story_neighbors(
        story=reorder_reference_story,
        filters={"status_id": reorder_reference_story.status_id},
        excludes={"ref__in": reordered_stories_ref},
    )
    return calculate_offset(
        reorder_reference_story, reorder_place, total_slots, neighbors
    )


async def reorder_stories(
    reordered_by: User,
    project: Project,
    workflow: Workflow,
    target_status_id: UUID,
    stories_refs: list[int],
    reorder: dict[str, Any] | None = None,
) -> None:
    # check target_status exists
    try:
        target_status = await workflows_repositories.get_workflow_status(
            status_id=target_status_id,
            filters={
                "workflow__project_id": project.id,
                "workflow__slug": workflow.slug,
            },
        )
    except WorkflowStatus.DoesNotExist as e:
        raise ex.InvalidStatusError(
            f"Status {target_status_id} doesn't exist in this project"
        ) from e

    # check anchor story exists
    if reorder:
        if reorder["ref"] in stories_refs:
            raise ex.InvalidStoryRefError(
                f"Ref {reorder['ref']} should not be part of the stories to reorder"
            )

        try:
            reorder_reference_story = await stories_repositories.get_story(
                ref=reorder["ref"],
                filters={
                    "workflow_id": workflow.id,
                    "status_id": target_status.id,
                },
            )
        except Story.DoesNotExist as e:
            raise ex.InvalidStoryRefError(
                f"Ref {reorder['ref']} doesn't exist in this project"
            ) from e
        reorder_place = reorder["place"]
    else:
        reorder_reference_story = None
        reorder_place = None

    # check all stories "to reorder" exist
    stories_to_reorder = await stories_repositories.list_stories_to_reorder(
        ref__in=stories_refs, filters={"workflow_id": workflow.id}
    )
    if len(stories_to_reorder) < len(stories_refs):
        raise ex.InvalidStoryRefError("One or more refs don't exist in this project")

    # calculate offset
    offset, pre_order = await _calculate_offset(
        total_stories_to_reorder=len(stories_to_reorder),
        target_status=target_status,
        reorder_reference_story=reorder_reference_story,
        reorder_place=reorder_place,
        reordered_stories_ref=stories_refs,
    )
    if offset == 0:
        # There is not enough space left between the stories where stories_to_reorder need to be inserted
        # We need to move more stories, this should happen very infrequently thanks to the offset
        after_stories = stories_repositories.list_stories_qs(
            filters={
                "status_id": reorder_reference_story.status_id,
                "order__gt": pre_order,
            },
            excludes={"ref__in": stories_refs},
            order_by=["status", "order"],
        )
        total_slots = len(stories_to_reorder) + 1
        async for nearby_after_story in after_stories:
            if nearby_after_story.order - pre_order < total_slots:
                stories_to_reorder.append(nearby_after_story)
                total_slots += 1
            else:
                offset = (nearby_after_story.order - pre_order) // total_slots
                break
        else:
            offset = DEFAULT_ORDER_OFFSET

    # update stories
    stories_to_update = []
    stories_with_changed_status = []
    for i, story in enumerate(stories_to_reorder):
        if story.status_id != target_status.id:
            stories_with_changed_status.append(story)

        story.status = target_status
        story.order = pre_order + (offset * (i + 1))
        stories_to_update.append(story)

    # save stories
    await stories_repositories.bulk_update_stories(
        objs_to_update=stories_to_update, fields_to_update=["status", "order"]
    )

    reorder_story_serializer = ReorderStoriesSerializer(
        status_id=target_status.id,
        status=target_status,
        stories=stories_refs,
        reorder=reorder,
    )

    # event
    await stories_events.emit_when_stories_are_reordered(
        project=project, reorder=reorder_story_serializer
    )

    # notifications
    for story in stories_with_changed_status:
        await stories_notifications.notify_when_story_status_change(
            story=story,
            status=story.status.name,
            emitted_by=reordered_by,
        )


async def _calculate_next_order(status_id: UUID) -> int:
    latest_story_order = await get_latest_story_order(status_id)

    return DEFAULT_ORDER_OFFSET + (latest_story_order if latest_story_order else 0)


##########################################################
# delete story
##########################################################


async def delete_story(story: Story, deleted_by: User) -> bool:
    deleted = await stories_repositories.delete_story(story_id=story.id)
    if deleted > 0:
        await stories_events.emit_event_when_story_is_deleted(
            project=story.project, ref=story.ref, deleted_by=deleted_by
        )
        await stories_notifications.notify_when_story_is_deleted(
            story=story,
            emitted_by=deleted_by,
        )
        return True
    return False


##########################################################
# story description state and update log (async, called by the consumer)
##########################################################


def replay_description(checkpoint: bytes, updates: list[bytes]) -> Doc:
    doc = Doc()
    if checkpoint:
        doc.apply_update(checkpoint)
    for update in updates:
        doc.apply_update(update)
    return doc


async def get_story_description_doc(story: Story) -> Doc:
    # fetching order is important in case of a concurrent compaction
    # by fetching updates first, at worse we get redundant information, but we don't lose any
    updates = await stories_repositories.list_story_description_updates(
        story_id=story.id
    )
    document = await stories_repositories.get_story_description_document(
        story_id=story.id
    )
    return replay_description(
        checkpoint=document.checkpoint if document else b"",
        updates=[row.update for row in updates],
    )


async def append_story_description_update(
    story: Story, update: bytes
) -> StoryDescriptionUpdate:
    from stories.stories import tasks as stories_tasks

    async def defer_compaction() -> None:
        lock_key = f"compact-story-description-document-{story.b64id}"
        try:
            await stories_tasks.compact_story_description_document.configure(
                queueing_lock=lock_key, lock=lock_key, lock_mode="mutex"
            ).defer_async(story_id=story.b64id)
        except AlreadyEnqueued:
            pass

    try:
        async with transaction_atomic_async():
            row = await stories_repositories.create_story_description_update(
                story_id=story.id, update=update
            )
            count = await stories_repositories.count_story_description_updates(
                story_id=story.id
            )
            await stories_repositories.update_story(
                story_id=story.id,
                current_version=story.version,
                values={"modified_at": True},
            )
            if count > settings.EVENTS_COLLABORATION_COMPACTION_THRESHOLD:
                await transaction_on_commit_async(defer_compaction)()
    except IntegrityError as e:
        if _is_story_foreign_key_violation(e):
            raise ex.StoryNoLongerExistsError(
                f"Story {story.id} was deleted during the collaboration session"
            ) from e
        raise
    return row


##########################################################
# compact story description document (sync, called by the task)
##########################################################


def compact_story_description_document(story_id: UUID) -> int:
    with transaction.atomic():
        document = (
            stories_repositories.get_or_create_story_description_document_for_update(
                story_id=story_id
            )
        )
        if document is None:
            return 0
        updates = stories_repositories.list_story_description_updates_sync(
            story_id=story_id
        )
        if not updates:
            return 0
        checkpoint = replay_description(
            checkpoint=document.checkpoint,
            updates=[row.update for row in updates],
        ).get_update()
        stories_repositories.update_story_description_document_checkpoint(
            story_id=story_id, checkpoint=checkpoint
        )
        stories_repositories.delete_story_description_updates(
            ids=[row.id for row in updates]
        )
    return len(updates)
