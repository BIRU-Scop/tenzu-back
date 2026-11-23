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
from django.test import override_settings
from pycrdt import (
    create_awareness_message,
    create_update_message,
)

from events import channels
from events.consumers import QUERY_AWARENESS_MESSAGE, CollaborationCloseCode
from tests.events.collaboration_helper import (
    INVALID_TOKEN,
    READER_PERMISSIONS,
    REFUSAL_CLOSE_CODES,
    SIGNIN_TIMEOUT_SECONDS,
    SYNC_STEP1_MESSAGE,
    WRITER_PERMISSIONS,
    close_event,
    connect,
    connected_reader,
    connected_writer,
    count_description_updates,
    delete_story,
    demote_to_reader,
    drain_messages,
    make_signin_message,
    make_sync_step2_message,
    open_connection,
    read_state,
    receive_messages,
    receive_state,
    refused_connection,
    send_signin,
    send_update,
    wait_for_description_updates,
)
from tests.utils import factories as f
from tests.utils.events import build_consumer
from tests.utils.yjs import (
    HELLO_UPDATE,
    WORLD_UPDATE,
    make_concurrent_text_updates,
    read_text,
)

pytestmark = pytest.mark.django_db

AWARENESS_MESSAGE = create_awareness_message(b"\x00")
SIGNOUT_RESPONSE = {"type": "action", "status": "ok", "action": {"command": "signout"}}


##########################################################
# opening a session
##########################################################


async def test_writer_update_does_not_reach_a_connection_awaiting_signin(story, writer):
    async with open_connection(story.project, story.ref) as communicator:
        await send_update(writer, HELLO_UPDATE)

        assert await communicator.receive_nothing()


async def test_signin_replays_checkpoint_and_update(
    story,
):
    await f.create_story_description_document(story=story, checkpoint=HELLO_UPDATE)
    await f.create_story_description_update(story=story, update=WORLD_UPDATE)
    async with connected_writer(story) as writer:
        state = await read_state(writer)

        assert read_text(state) == "Hello world"


async def test_signin_answers_the_sync_step1_sent_before_it(story):
    await f.create_story_description_document(story=story, checkpoint=HELLO_UPDATE)
    async with open_connection(story.project, story.ref) as communicator:
        await communicator.send_to(bytes_data=SYNC_STEP1_MESSAGE)

        await send_signin(communicator, story.project.created_by)

        assert read_text(await receive_state(communicator)) == "Hello"


@pytest.mark.parametrize(
    "max_pending_messages, expected_pending_messages",
    [
        (1, [AWARENESS_MESSAGE]),
        (2, [AWARENESS_MESSAGE, create_update_message(HELLO_UPDATE)]),
    ],
    ids=["limit-1", "limit-2"],
)
async def test_messages_sent_before_signin_reach_other_clients_in_their_order_up_to_the_limit(
    story, writer, max_pending_messages, expected_pending_messages
):
    with override_settings(
        EVENTS_COLLABORATION_SIGNIN_MAX_PENDING_MESSAGES=max_pending_messages
    ):
        await drain_messages(writer)
        membership = await f.create_member(story.project, WRITER_PERMISSIONS)
        async with open_connection(story.project, story.ref) as communicator:
            await communicator.send_to(bytes_data=AWARENESS_MESSAGE)
            await send_update(communicator, HELLO_UPDATE)

            await send_signin(communicator, membership.user)

            assert await receive_messages(writer) == [
                SYNC_STEP1_MESSAGE,
                QUERY_AWARENESS_MESSAGE,
                *expected_pending_messages,
            ]


async def test_reader_update_sent_before_signin_does_not_reach_other_clients(
    story, writer
):
    await drain_messages(writer)
    membership = await f.create_member(story.project, READER_PERMISSIONS)
    async with open_connection(story.project, story.ref) as communicator:
        await send_update(communicator, HELLO_UPDATE)

        await send_signin(communicator, membership.user)

        assert await receive_messages(writer) == [
            SYNC_STEP1_MESSAGE,
            QUERY_AWARENESS_MESSAGE,
        ]


@pytest.mark.usefixtures("short_signin_timeout")
async def test_connection_awaiting_signin_closes_4401_past_the_signin_timeout(story):
    async with open_connection(story.project, story.ref) as communicator:
        assert await communicator.receive_output() == close_event(
            CollaborationCloseCode.UNAUTHENTICATED
        )


@pytest.mark.usefixtures("short_signin_timeout")
async def test_refused_connection_receives_nothing_past_the_signin_timeout(story):
    async with refused_connection(story, "missing-token") as communicator:
        await communicator.receive_output()

        assert await communicator.receive_nothing(timeout=2 * SIGNIN_TIMEOUT_SECONDS)


@pytest.mark.usefixtures("short_signin_timeout")
async def test_signed_in_connection_receives_nothing_past_the_signin_timeout(story):
    async with connected_writer(story) as writer:
        await drain_messages(writer)

        assert await writer.receive_nothing(timeout=2 * SIGNIN_TIMEOUT_SECONDS)


@pytest.mark.parametrize("refusal, expected_code", list(REFUSAL_CLOSE_CODES.items()))
async def test_signin_closes_with_the_refusal_code(story, refusal, expected_code):
    async with refused_connection(story, refusal) as communicator:
        event = await communicator.receive_output()

        assert event == close_event(expected_code)


async def test_signin_after_a_refusal_is_ignored(story):
    async with refused_connection(story, "invalid-token") as communicator:
        await communicator.receive_output()

        await send_signin(communicator, story.project.created_by)

        assert await communicator.receive_nothing()


async def test_signin_after_a_signin_is_ignored(story):
    async with connected_reader(story) as reader:
        await drain_messages(reader)

        await reader.send_json_to(make_signin_message(INVALID_TOKEN))

        assert await reader.receive_nothing()


##########################################################
# relaying messages
##########################################################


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
async def test_reader_update_does_not_reach_other_clients(story, writer, make_message):
    async with connected_reader(story) as reader:
        await drain_messages(reader)
        await drain_messages(writer)

        await reader.send_to(bytes_data=make_message(HELLO_UPDATE))

        assert await writer.receive_nothing()


##########################################################
# saving updates
##########################################################


async def test_writer_update_is_saved(story, writer):
    await send_update(writer, HELLO_UPDATE)

    updates = await wait_for_description_updates(story, 1)

    assert [read_text(update) for update in updates] == ["Hello"]


##########################################################
# losing access during a session
##########################################################


@pytest.mark.usefixtures("expired_permission_ttl")
@pytest.mark.parametrize("message_sender", ["member", "writer"])
@pytest.mark.parametrize(
    "lose_permission, expected_code",
    [
        (f.remove_member, CollaborationCloseCode.FORBIDDEN),
        (demote_to_reader, CollaborationCloseCode.MODIFY_PERMISSION_LOST),
    ],
    ids=["removed-member", "demoted-writer"],
)
async def test_lost_permission_closes_with_its_code(
    story, writer, lose_permission, expected_code, message_sender
):
    membership = await f.create_member(story.project, WRITER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as member:
        await drain_messages(member)
        await drain_messages(writer)
        await lose_permission(membership)

        senders = {"member": member, "writer": writer}
        await send_update(senders[message_sender], HELLO_UPDATE)

        assert await member.receive_output() == close_event(expected_code)


@pytest.mark.usefixtures("expired_permission_ttl")
async def test_update_from_a_closed_connection_does_not_reach_other_clients(
    story, writer
):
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


@pytest.mark.usefixtures("expired_permission_ttl")
async def test_update_relayed_to_a_closed_connection_does_not_reach_it(story, writer):
    membership = await f.create_member(story.project, WRITER_PERMISSIONS)
    async with connect(membership.user, story.project, story.ref) as member:
        await drain_messages(member)
        await drain_messages(writer)
        await demote_to_reader(membership)
        await send_update(writer, HELLO_UPDATE)
        await member.receive_output()

        await send_update(writer, WORLD_UPDATE)

        assert await member.receive_nothing()


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
async def test_deleted_story_closes_4404(story, writer):
    await drain_messages(writer)
    await delete_story(story)

    await send_update(writer, HELLO_UPDATE)
    await writer.receive_from()

    assert await writer.receive_output() == close_event(
        CollaborationCloseCode.NOT_FOUND
    )


##########################################################
# disconnecting
##########################################################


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
