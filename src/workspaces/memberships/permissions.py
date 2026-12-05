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

from enum import Enum

from memberships.permissions import CanModifyAssociatedRole, HasPermission, IsMember
from permissions import (
    IsAuthenticated,
    IsRelatedToTheUser,
    PermissionComponent,
)
from permissions.choices import WorkspacePermissions
from users.models import AnyUser, User
from workspaces.memberships.models import WorkspaceMembership


class HasOverlappingWorkspace(PermissionComponent):
    async def is_authorized(self, user: AnyUser, obj: User = None) -> bool:
        from workspaces.memberships import repositories as ws_memberships_repositories

        if not obj:
            return False

        return await ws_memberships_repositories.exists_membership(
            WorkspaceMembership,
            filters={"user_id": user.id, "workspace__memberships__user_id": obj.id},
        )


class WorkspaceMembershipPermissionsCheck(Enum):
    VIEW = IsAuthenticated() & IsMember("workspace")
    MODIFY = (
        IsAuthenticated()
        & HasPermission(
            "workspace",
            WorkspacePermissions.CREATE_MODIFY_MEMBER,
            access_fields="workspace",
        )
        & CanModifyAssociatedRole("workspace")
    )
    DELETE = IsAuthenticated() & (
        (
            HasPermission(
                "workspace",
                WorkspacePermissions.DELETE_MEMBER,
                access_fields="workspace",
            )
            & CanModifyAssociatedRole("workspace")
        )
        | IsRelatedToTheUser("user")
    )


class WorkspaceRolePermissionsCheck(Enum):
    VIEW = IsAuthenticated() & IsMember(
        "workspace",
    )
