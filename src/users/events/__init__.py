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
import asyncio

from events import events_manager
from memberships import repositories as memberships_repositories
from projects.memberships.models import ProjectMembership
from users.events.content import DeleteUserContent, UpdateUserContent
from users.models import User
from workspaces.memberships.models import WorkspaceMembership

DELETE_USER = "users.delete"
UPDATE_USER = "users.update"


async def emit_event_when_user_is_deleted(user: User) -> None:
    await events_manager.publish_on_user_channel(
        user=user,
        type=DELETE_USER,
        content=DeleteUserContent(user_id=user.id),
    )


async def emit_event_when_user_is_updated(user: User) -> None:
    content = UpdateUserContent(user=user)
    publications = [
        events_manager.publish_on_user_channel(
            user=user,
            type=UPDATE_USER,
            content=content,
        )
    ]
    for ws_membership in await memberships_repositories.list_memberships(
        WorkspaceMembership, filters={"user_id": user.id}, order_by=[]
    ):
        publications.append(
            events_manager.publish_on_workspace_channel(
                workspace=ws_membership.workspace_id,
                type=UPDATE_USER,
                content=content,
            )
        )
    for pj_membership in await memberships_repositories.list_memberships(
        ProjectMembership, filters={"user_id": user.id}, order_by=[]
    ):
        publications.append(
            events_manager.publish_on_project_channel(
                project=pj_membership.project_id,
                type=UPDATE_USER,
                content=content,
            )
        )

    await asyncio.gather(*publications)
