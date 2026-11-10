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
import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from channels.testing import WebsocketCommunicator
from django.conf import settings
from pycrdt import (
    Doc,
    create_sync_message,
    create_update_message,
    read_message,
    write_message,
)

from configurations.asgi import application
from events.consumers import SYNC_ANSWER_WRITE_MESSAGE_HEADER
from ninja_jwt.tokens import AccessToken
from permissions.choices import ProjectPermissions
from projects.memberships import services as project_memberships_services
from projects.memberships.models import ProjectMembership
from projects.projects.models import Project
from stories.stories import services as stories_services
from stories.stories.models import Story, StoryDescriptionUpdate
from tests.utils import factories as f
from tests.utils.bad_params import INVALID_B64ID, NOT_EXISTING_REF
from users.models import User

ORIGIN_HEADER = (b"origin", f"http://{settings.ALLOWED_HOSTS[0]}".encode())
FLUSH_TIMEOUT_SECONDS = 2
POLL_INTERVAL_SECONDS = 0.01
WRITER_PERMISSIONS = [
    ProjectPermissions.VIEW_STORY.value,
    ProjectPermissions.MODIFY_STORY.value,
]
READER_PERMISSIONS = [ProjectPermissions.VIEW_STORY.value]


##########################################################
# messages
##########################################################


async def drain_messages(communicator: WebsocketCommunicator) -> list[bytes | str]:
    messages: list[bytes | str] = []
    while not await communicator.receive_nothing():
        messages.append(await communicator.receive_from())
    return messages


async def read_state(communicator: WebsocketCommunicator) -> bytes:
    await communicator.send_to(bytes_data=create_sync_message(Doc()))
    while True:
        message = await communicator.receive_from()
        if message[:2] == SYNC_ANSWER_WRITE_MESSAGE_HEADER:
            return read_message(message[2:])


def close_event(code: int) -> dict:
    return {"type": "websocket.close", "code": code}


async def send_update(communicator: WebsocketCommunicator, update: bytes) -> None:
    await communicator.send_to(bytes_data=create_update_message(update))


def make_sync_step2_message(update: bytes) -> bytes:
    return SYNC_ANSWER_WRITE_MESSAGE_HEADER + write_message(update)


##########################################################
# database
##########################################################


async def wait_for_description_updates(story: Story, count: int) -> list[bytes]:
    deadline = time.monotonic() + FLUSH_TIMEOUT_SECONDS
    while True:
        updates = [
            row.update
            async for row in StoryDescriptionUpdate.objects.filter(
                story=story
            ).order_by("id")
        ]
        if len(updates) >= count or time.monotonic() >= deadline:
            return updates
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


async def count_description_updates(story: Story) -> int:
    return await StoryDescriptionUpdate.objects.filter(story=story).acount()


async def create_member(story: Story, permissions: list[str]) -> ProjectMembership:
    role = await f.create_project_role(
        project=story.project, permissions=permissions, is_owner=False
    )
    return await f.create_project_membership(
        user=await f.create_user(), project=story.project, role=role
    )


async def remove_member(membership: ProjectMembership) -> None:
    await project_memberships_services.delete_project_membership(
        membership, user=membership.project.created_by
    )


async def demote_to_reader(membership: ProjectMembership) -> None:
    await project_memberships_services.update_project_role(
        membership.role, values={"permissions": READER_PERMISSIONS}
    )


async def delete_story(story: Story) -> None:
    await stories_services.delete_story(story, deleted_by=story.project.created_by)


##########################################################
# connected clients
##########################################################


@asynccontextmanager
async def connect(
    user: User,
    project: Project,
    story_ref: int | str,
    *,
    project_id: str | None = None,
    token: str | None = None,
) -> AsyncIterator[WebsocketCommunicator]:
    if project_id is None:
        project_id = project.b64id
    if token is None:
        token = str(AccessToken.for_user(user))
    communicator = WebsocketCommunicator(
        application,
        f"/collaboration/{project_id}/{story_ref}?token={token}",
        headers=[ORIGIN_HEADER],
    )
    connected, _ = await communicator.connect()
    assert connected, "a refusal comes after accept(), never as a rejected handshake"
    try:
        yield communicator
    finally:
        await communicator.disconnect()


@asynccontextmanager
async def connected_writer(story: Story) -> AsyncIterator[WebsocketCommunicator]:
    membership = await create_member(story, WRITER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as writer:
        yield writer


@asynccontextmanager
async def connected_reader(story: Story) -> AsyncIterator[WebsocketCommunicator]:
    membership = await create_member(story, READER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as reader:
        yield reader


@asynccontextmanager
async def refused_connection(
    story: Story, refusal: str, project_template
) -> AsyncIterator[WebsocketCommunicator]:
    owner = story.project.created_by
    match refusal:
        case "missing-token":
            arguments = dict(user=owner, story_ref=story.ref, token="")
        case "invalid-token":
            arguments = dict(user=owner, story_ref=story.ref, token="not-a-token")
        case "invalid-project-id":
            arguments = dict(user=owner, story_ref=story.ref, project_id=INVALID_B64ID)
        case "non-numeric-story-ref":
            arguments = dict(user=owner, story_ref="abc")
        case "unknown-story":
            arguments = dict(user=owner, story_ref=NOT_EXISTING_REF)
        case "story-of-another-project":
            other_project = await f.create_project(project_template)
            await f.create_story(project=other_project)
            other_story = await f.create_story(project=other_project)
            arguments = dict(user=owner, story_ref=other_story.ref)
        case "non-member":
            arguments = dict(user=await f.create_user(), story_ref=story.ref)
        case _:
            raise ValueError(refusal)
    async with connect(project=story.project, **arguments) as communicator:
        yield communicator
