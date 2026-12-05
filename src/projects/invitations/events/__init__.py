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
from typing import Iterable
from uuid import UUID

from events import events_manager
from projects.invitations.events.content import (
    ProjectAcceptInvitationContent,
    ProjectInvitationContent,
)
from projects.invitations.models import ProjectInvitation
from projects.memberships.models import ProjectMembership
from projects.projects.models import Project
from workspaces.memberships.models import WorkspaceMembership

CREATE_PROJECT_INVITATION = "projectinvitations.create"
UPDATE_PROJECT_INVITATION = "projectinvitations.update"
ACCEPT_PROJECT_INVITATION = "projectinvitations.accept"
REVOKE_PROJECT_INVITATION = "projectinvitations.revoke"
DENY_PROJECT_INVITATION = "projectinvitations.deny"
DELETE_PROJECT_INVITATION = "projectinvitations.delete"


async def emit_event_when_project_invitations_are_created(
    project: Project, invitations: Iterable[ProjectInvitation]
) -> None:
    # Publish event on every user channel
    publications = [
        events_manager.publish_on_user_channel(
            user=invitation.user,  # type: ignore[arg-type]
            type=CREATE_PROJECT_INVITATION,
            content=ProjectInvitationContent(
                user_id=invitation.user_id,
                workspace_id=project.workspace_id,
                project_id=invitation.project_id,
                self_recipient=True,
            ),
        )
        for invitation in filter(lambda i: i.user, invitations)
    ]

    # Publish on the project channel
    if invitations:
        publications.append(
            events_manager.publish_on_project_channel(
                project=project,
                type=CREATE_PROJECT_INVITATION,
                content=ProjectInvitationContent(
                    user_id=None,
                    workspace_id=project.workspace_id,
                    project_id=project.id,
                    self_recipient=False,
                ),
            )
        )

    await asyncio.gather(*publications)


async def emit_event_when_project_invitation_is_updated(
    invitation: ProjectInvitation,
) -> None:
    await events_manager.publish_on_project_channel(
        project=invitation.project,
        type=UPDATE_PROJECT_INVITATION,
        content=ProjectInvitationContent(
            user_id=invitation.user_id,
            workspace_id=invitation.project.workspace_id,
            project_id=invitation.project.id,
            self_recipient=False,
        ),
    )
    if invitation.user_id:
        await events_manager.publish_on_user_channel(
            user=invitation.user_id,
            type=UPDATE_PROJECT_INVITATION,
            content=ProjectInvitationContent(
                user_id=invitation.user_id,
                workspace_id=invitation.project.workspace_id,
                project_id=invitation.project_id,
                self_recipient=True,
            ),
        )


async def emit_event_when_project_invitations_are_updated(
    invitations: list[ProjectInvitation],
) -> None:
    await asyncio.gather(
        *(
            emit_event_when_project_invitation_is_updated(invitation)
            for invitation in invitations
        )
    )


async def emit_event_when_project_invitation_is_accepted(
    invitation: ProjectInvitation,
    membership: ProjectMembership,
    workspace_membership: WorkspaceMembership | None,
) -> None:
    content = ProjectAcceptInvitationContent(
        user_id=invitation.user_id,
        workspace_id=invitation.project.workspace_id,
        project_id=invitation.project.id,
        self_recipient=False,
        membership=membership,
        workspace_membership=workspace_membership,
    )
    await events_manager.publish_on_project_channel(
        project=invitation.project,
        type=ACCEPT_PROJECT_INVITATION,
        content=content,
    )
    if workspace_membership is not None:
        # for workspace members update
        await events_manager.publish_on_workspace_channel(
            workspace=workspace_membership.workspace_id,
            type=ACCEPT_PROJECT_INVITATION,
            content=content,
        )
    content.self_recipient = True
    if invitation.user:
        await events_manager.publish_on_user_channel(
            user=invitation.user,
            type=ACCEPT_PROJECT_INVITATION,
            content=content,
        )


async def emit_event_when_project_invitation_is_revoked(
    invitation: ProjectInvitation,
) -> None:
    await events_manager.publish_on_project_channel(
        project=invitation.project,
        type=REVOKE_PROJECT_INVITATION,
        content=ProjectInvitationContent(
            user_id=invitation.user_id,
            workspace_id=invitation.project.workspace_id,
            project_id=invitation.project.id,
            self_recipient=False,
        ),
    )
    if invitation.user:
        await events_manager.publish_on_user_channel(
            user=invitation.user,
            type=REVOKE_PROJECT_INVITATION,
            content=ProjectInvitationContent(
                user_id=invitation.user_id,
                workspace_id=invitation.project.workspace_id,
                project_id=invitation.project_id,
                self_recipient=True,
            ),
        )


async def emit_event_when_project_invitation_is_denied(
    invitation: ProjectInvitation,
) -> None:
    await events_manager.publish_on_project_channel(
        project=invitation.project,
        type=DENY_PROJECT_INVITATION,
        content=ProjectInvitationContent(
            user_id=invitation.user_id,
            workspace_id=invitation.project.workspace_id,
            project_id=invitation.project.id,
            self_recipient=False,
        ),
    )
    if invitation.user:
        await events_manager.publish_on_user_channel(
            user=invitation.user,
            type=DENY_PROJECT_INVITATION,
            content=ProjectInvitationContent(
                user_id=invitation.user_id,
                workspace_id=invitation.project.workspace_id,
                project_id=invitation.project_id,
                self_recipient=True,
            ),
        )


async def emit_event_when_project_invitation_is_deleted(
    invitation_or_membership: ProjectInvitation | ProjectMembership, workspace_id: UUID
) -> None:
    await events_manager.publish_on_project_channel(
        project=invitation_or_membership.project_id,
        type=DELETE_PROJECT_INVITATION,
        content=ProjectInvitationContent(
            user_id=invitation_or_membership.user_id,
            workspace_id=workspace_id,
            project_id=invitation_or_membership.project_id,
            self_recipient=False,
        ),
    )
