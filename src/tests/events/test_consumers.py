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
from unittest.mock import patch

import pytest
from django.db import DatabaseError
from pycrdt import (
    create_awareness_message,
    create_update_message,
)

from events import channels
from events.consumers import CollaborationCloseCode
from tests.events.collaboration_helper import (
    WRITER_PERMISSIONS,
    close_event,
    connect,
    connected_reader,
    connected_writer,
    count_description_updates,
    delete_story,
    demote_to_reader,
    drain_messages,
    make_sync_step2_message,
    read_state,
    refused_connection,
    send_update,
    wait_for_description_updates,
)
from tests.utils import factories as f
from tests.utils.events import build_consumer
from tests.utils.yjs import make_concurrent_text_updates, make_text_updates, read_text

pytestmark = pytest.mark.django_db

HELLO_UPDATE, WORLD_UPDATE = make_text_updates("Hello", " world")
FLUSH_GRACE_SECONDS = 0.3
UPDATE_INTERVAL_SECONDS = 0.02
AWARENESS_MESSAGE = create_awareness_message(b"\x00")
SAVE_NOW = {"command": "save_now"}
SAVE_STATUS_SAVED = {"type": "save_status", "status": "saved"}
SAVE_STATUS_ERROR = {"type": "save_status", "status": "error"}
SIGNOUT_RESPONSE = {"type": "action", "status": "ok", "action": {"command": "signout"}}

REFUSALS = {
    "missing-token": CollaborationCloseCode.UNAUTHENTICATED,
    "invalid-token": CollaborationCloseCode.UNAUTHENTICATED,
    "invalid-project-id": CollaborationCloseCode.INVALID_ID,
    "non-numeric-story-ref": CollaborationCloseCode.INVALID_ID,
    "unknown-story": CollaborationCloseCode.NOT_FOUND,
    "story-of-another-project": CollaborationCloseCode.NOT_FOUND,
    "non-member": CollaborationCloseCode.FORBIDDEN,
}


##########################################################
# opening a session
##########################################################


async def test_connect_replays_checkpoint_and_update(
    story,
):
    await f.create_story_description_document(story=story, checkpoint=HELLO_UPDATE)
    await f.create_story_description_update(story=story, update=WORLD_UPDATE)
    async with connected_writer(story) as writer:
        state = await read_state(writer)

        assert read_text(state) == "Hello world"


@pytest.mark.parametrize("refusal, expected_code", list(REFUSALS.items()))
async def test_connect_refuses_with_a_close_code(
    story, project_template, refusal, expected_code
):
    async with refused_connection(story, refusal, project_template) as communicator:
        event = await communicator.receive_output()

        assert event == close_event(expected_code)


async def test_writer_update_reaches_other_clients(story, writer):
    async with connected_reader(story) as reader:
        await drain_messages(reader)

        await send_update(writer, HELLO_UPDATE)

        assert await reader.receive_from() == create_update_message(HELLO_UPDATE)


async def test_reader_awareness_reaches_other_clients(story, writer):
    async with connected_reader(story) as reader:
        await drain_messages(reader)
        await drain_messages(writer)

        await reader.send_to(bytes_data=AWARENESS_MESSAGE)

        assert await writer.receive_from() == AWARENESS_MESSAGE


@pytest.mark.parametrize(
    "make_message",
    [create_update_message, make_sync_step2_message],
)
async def test_reader_cannot_modify(story, writer, make_message):
    async with connected_reader(story) as reader:
        await drain_messages(reader)
        await drain_messages(writer)

        await reader.send_to(bytes_data=make_message(HELLO_UPDATE))

        assert await writer.receive_nothing()


async def test_reader_cannot_save(story):
    async with connected_reader(story) as reader:
        await drain_messages(reader)

        await reader.send_json_to(SAVE_NOW)

        assert await reader.receive_nothing()


async def test_writer_update_saved(story, writer):
    await send_update(writer, HELLO_UPDATE)

    updates = await wait_for_description_updates(story, 1)

    assert [read_text(update) for update in updates] == ["Hello"]


async def test_typing_without_a_pause_is_saved(story, writer):
    assert await count_description_updates(story) == 0

    for update in make_text_updates(*(["x"] * 20)):
        await send_update(writer, update)
        await asyncio.sleep(UPDATE_INTERVAL_SECONDS)

    assert await count_description_updates(story) >= 1


@pytest.mark.usefixtures("long_flush_delays")
async def test_save_now_writes_and_confirms(story, writer):
    await send_update(writer, HELLO_UPDATE)
    await drain_messages(writer)

    await writer.send_json_to(SAVE_NOW)

    assert (
        await writer.receive_json_from(),
        await count_description_updates(story),
    ) == (SAVE_STATUS_SAVED, 1)


@pytest.mark.usefixtures("expired_permission_ttl")
async def test_remove_view_permission_closes_4403(story):
    membership = await f.create_member(story.project, WRITER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as member:
        await drain_messages(member)
        await f.remove_member(membership)

        await send_update(member, HELLO_UPDATE)

        assert await member.receive_output() == close_event(
            CollaborationCloseCode.FORBIDDEN
        )


@pytest.mark.usefixtures("expired_permission_ttl")
async def test_messages_after_a_remove_member_of_the_story_are_ignored(story, writer):
    membership = await f.create_member(story.project, WRITER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as member:
        await drain_messages(member)
        await drain_messages(writer)
        await f.remove_member(membership)
        await send_update(member, HELLO_UPDATE)
        await member.receive_output()

        await send_update(member, WORLD_UPDATE)

        assert await writer.receive_nothing()


async def test_removed_member_still_writes_before_ttl(
    story,
):
    membership = await f.create_member(story.project, WRITER_PERMISSIONS)
    async with (
        connected_reader(story) as reader,
        connect(membership.user, story.project, story.ref) as member,
    ):
        await drain_messages(member)
        await drain_messages(reader)
        await f.remove_member(membership)
        # default TTL: permissions are not rechecked yet
        await send_update(member, HELLO_UPDATE)

        assert await reader.receive_from() == create_update_message(HELLO_UPDATE)


@pytest.mark.usefixtures("expired_permission_ttl")
async def test_lost_modify_permission_closes_4490(story):
    membership = await f.create_member(story.project, WRITER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as member:
        await drain_messages(member)
        await demote_to_reader(membership)

        await send_update(member, HELLO_UPDATE)

        assert await member.receive_output() == close_event(
            CollaborationCloseCode.MODIFY_PERMISSION_LOST
        )


@pytest.mark.usefixtures("expired_permission_ttl", "long_flush_delays")
async def test_lost_modify_permission_saves_pending_updates(
    story,
):
    membership = await f.create_member(story.project, WRITER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as member:
        await drain_messages(member)
        await send_update(member, HELLO_UPDATE)  # pending
        await drain_messages(member)
        await demote_to_reader(membership)

        await send_update(member, WORLD_UPDATE)
        await member.receive_output()

        updates = await wait_for_description_updates(story, 1)

        assert [read_text(update) for update in updates] == ["Hello"]


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
@pytest.mark.usefixtures("long_flush_delays")
async def test_deleted_story_closes_4404(story, writer):
    await send_update(writer, HELLO_UPDATE)
    await drain_messages(writer)
    await delete_story(story)

    await writer.send_json_to(SAVE_NOW)

    assert await writer.receive_output() == close_event(
        CollaborationCloseCode.NOT_FOUND
    )


@pytest.mark.usefixtures("long_flush_delays")
async def test_disconnect_saves_pending_updates(story, writer):
    await send_update(writer, HELLO_UPDATE)
    await drain_messages(writer)
    await writer.disconnect()
    assert await count_description_updates(story) == 1


async def test_every_writer_update_is_applied(story, writer):
    hello, world = make_concurrent_text_updates("Hello", " world")
    async with connected_writer(story) as other_writer:
        await send_update(writer, hello)
        await send_update(other_writer, world)
        await drain_messages(writer)
        await drain_messages(other_writer)
        await writer.disconnect()
        await other_writer.disconnect()
    async with connected_writer(story) as late_writer:
        assert read_text(await read_state(late_writer)) == "Hello world"


@pytest.mark.usefixtures("long_flush_delays")
async def test_save_fails_with_status_error_message(
    writer,
):
    await send_update(writer, HELLO_UPDATE)
    await drain_messages(writer)

    with patch(
        "events.consumers.stories_services.append_story_description_update",
        autospec=True,
        side_effect=DatabaseError(),
    ):
        await writer.send_json_to(SAVE_NOW)

        assert await writer.receive_json_from() == SAVE_STATUS_ERROR


##########################################################
# EventConsumer: signing out
##########################################################


async def test_unsubscribe_all_discards_every_channel_from_the_channel_layer():
    user = f.build_user()
    consumer = await build_consumer(
        user=user, subscribed={channels.user_channel(user), "projects.p1"}
    )

    await consumer.unsubscribe_all()

    assert consumer.channel_layer.groups == {}


async def test_send_action_response_unsubscribes_every_channel_when_the_action_is_signout():
    user = f.build_user()
    consumer = await build_consumer(
        user=user, subscribed={channels.user_channel(user), "projects.p1"}
    )

    await consumer.send_action_response(
        {"data": SIGNOUT_RESPONSE, "sender_channel_name": "another-consumer"}
    )

    assert consumer._subscribed_channels == set()


async def test_send_action_response_sets_the_scope_user_to_anonymous_when_the_action_is_signout():
    user = f.build_user()
    consumer = await build_consumer(user=user, subscribed={channels.user_channel(user)})

    await consumer.send_action_response(
        {"data": SIGNOUT_RESPONSE, "sender_channel_name": "another-consumer"}
    )

    assert not consumer.scope["user"].is_authenticated


async def test_send_action_response_sends_the_signout_response_when_the_sender_is_another_consumer():
    user = f.build_user()
    consumer = await build_consumer(user=user, subscribed={channels.user_channel(user)})

    await consumer.send_action_response(
        {"data": SIGNOUT_RESPONSE, "sender_channel_name": "another-consumer"}
    )

    assert consumer.sent == [SIGNOUT_RESPONSE]


async def test_send_action_response_sends_nothing_when_the_sender_is_this_consumer():
    user = f.build_user()
    consumer = await build_consumer(user=user, subscribed={channels.user_channel(user)})

    await consumer.send_action_response(
        {"data": SIGNOUT_RESPONSE, "sender_channel_name": consumer.channel_name}
    )

    assert consumer.sent == []


async def test_send_action_response_sends_the_signin_response_to_its_sender():
    user = f.build_user()
    consumer = await build_consumer(user=user, subscribed=set())
    signin_response = {
        "type": "action",
        "status": "ok",
        "action": {"command": "signin"},
        "content": {"channel": channels.user_channel(user)},
    }

    await consumer.send_action_response(
        {"data": signin_response, "sender_channel_name": consumer.channel_name}
    )

    assert consumer.sent == [signin_response]
