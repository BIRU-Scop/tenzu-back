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

import random
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final
from uuid import UUID

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db.models import Model
from faker import Faker
from ninja import UploadedFile

from base.sampledata import constants
from comments.models import Comment
from commons.utils.colors import NUM_COLORS
from commons.utils.ordering import DEFAULT_ORDER_OFFSET
from memberships.choices import InvitationStatus
from ninja_jwt.utils import aware_utcnow
from projects.invitations import repositories as pj_invitations_repositories
from projects.invitations.models import ProjectInvitation
from projects.memberships import repositories as pj_memberships_repositories
from projects.memberships.models import ProjectMembership, ProjectRole
from projects.projects import services as projects_services
from projects.projects.models import Project
from projects.projects.services import _get_default_template
from projects.references import (
    get_multiple_new_project_reference_ids,
)
from stories.assignments.models import StoryAssignment
from stories.stories.models import Story, StoryDescriptionDocument
from users.models import User
from workflows.models import WorkflowStatus
from workspaces.invitations import repositories as ws_invitations_repositories
from workspaces.invitations.models import WorkspaceInvitation
from workspaces.memberships import repositories as ws_memberships_repositories
from workspaces.memberships.models import WorkspaceMembership, WorkspaceRole
from workspaces.workspaces import services as workspaces_services
from workspaces.workspaces.models import Workspace

fake: Faker = Faker()
Faker.seed(0)
random.seed(0)


MEDIA_DIR: Final[Path] = Path(__file__).parent.joinpath("media")
PROJECT_LOGOS_DIR: Final[Path] = MEDIA_DIR.joinpath("projects")
USER_AVATARS_DIR: Final[Path] = MEDIA_DIR.joinpath("users")


################################
# USERS
################################


async def create_user(
    username: str,
    full_name: str | None = None,
    email: str | None = None,
    color: int | None = None,
    avatar_file: UploadedFile = None,
    save: bool = True,
) -> User:
    acceptance_date = aware_utcnow() if settings.REQUIRED_TERMS else None

    with ExitStack() as stack:
        if fake.boolean(chance_of_getting_true=constants.PROB_USER_WITH_AVATAR):
            if avatar_file is None and save:
                avatar = random.choice(list(USER_AVATARS_DIR.iterdir()))
                avatar_file = UploadedFile(
                    file=stack.enter_context(avatar.open("rb")), name=avatar.name
                )
        else:
            avatar_file = None
        user = User(
            username=username,
            full_name=full_name or fake.name(),
            email=email or f"{username}@tenzu.demo",
            color=color or fake.random_int(min=1, max=NUM_COLORS),
            is_active=True,
            date_verification=aware_utcnow(),
            accepted_terms_of_service=acceptance_date,
            accepted_privacy_policy=acceptance_date,
            avatar=avatar_file,
        )
        user.set_password("123123")
        if save:
            await user.asave()
        return user


################################
# WORKSPACES
################################


async def create_workspace(
    created_by: User, name: str | None = None, color: int | None = None
) -> Workspace:
    return (
        await workspaces_services._create_workspace(
            name=name or fake.bs()[:35],
            color=color or fake.random_int(min=1, max=NUM_COLORS),
            created_by=created_by,
        )
    )[0]


async def create_workspace_memberships(workspace: Workspace, users: list[User]) -> None:
    # get users except the creator of the workspace
    users_without_creator = [u for u in users if u.id != workspace.created_by_id]
    roles = [role async for role in workspace.roles.all()]
    owner_role = [r for r in roles if r.is_owner][0]
    other_roles = [r for r in roles if not r.is_owner]

    memberships = await WorkspaceMembership.objects.abulk_create(
        [
            WorkspaceMembership(
                user=user, workspace=workspace, role=random.choice(other_roles)
            )
            for user in users_without_creator
        ]
    )
    # hack to fill prefetch cache so that no db refresh is needed to sync memberships
    workspace._prefetched_objects_cache = {"roles": roles}
    workspace._prefetched_objects_cache["memberships"] = [
        WorkspaceMembership(
            user=workspace.created_by, workspace=workspace, role=owner_role
        ),
        *memberships,
    ]
    workspace._prefetched_objects_cache["members"] = users


async def create_workspace_membership(
    user: User, workspace: Workspace, role: WorkspaceRole
):
    await ws_memberships_repositories.create_workspace_membership(
        user=user, workspace=workspace, role=role
    )
    await create_workspace_invitation(
        user=user, workspace=workspace, role=role, status=InvitationStatus.ACCEPTED
    )


async def create_workspace_invitations(
    workspace: Workspace, invitees: list[User]
) -> None:
    # add accepted invitations for workspace memberships
    invitations = [
        WorkspaceInvitation(
            user=m.user,
            workspace=workspace,
            role=m.role,
            email=m.user.email,
            status=InvitationStatus.ACCEPTED,
            invited_by=workspace.created_by,
        )
        for m in workspace.memberships.all()
        if m.user_id != workspace.created_by_id
    ]

    random.shuffle(invitees)

    # get workspace roles
    roles = list(workspace.roles.all())

    # add between 0 and 5 pending invitations for registered users
    num_invitees = random.randint(0, 5)
    for user in invitees[:num_invitees]:
        invitations.append(
            WorkspaceInvitation(
                user=user,
                workspace=workspace,
                role=random.choice(roles),
                email=user.email,
                status=InvitationStatus.PENDING,
                invited_by=workspace.created_by,
            )
        )

    # add 0, 1 or 2 pending invitations for unregistered users
    num_invitees = random.randint(0, 2)
    for i in range(num_invitees):
        invitations.append(
            WorkspaceInvitation(
                user=None,
                workspace=workspace,
                role=random.choice(roles),
                email=f"email-{i}@email.com",
                status=InvitationStatus.PENDING,
                invited_by=workspace.created_by,
            )
        )

    # create invitations in bulk
    await ws_invitations_repositories.create_invitations(
        WorkspaceInvitation, objs=invitations
    )


async def create_workspace_invitation(
    user: User,
    workspace: Workspace,
    role: WorkspaceRole,
    status=InvitationStatus.PENDING,
):
    return await WorkspaceInvitation.objects.acreate(
        user=user, email=user.email, workspace=workspace, role=role, status=status
    )


################################
# PROJECTS
################################


async def get_project_with_related_info(id: UUID) -> Project:
    return await (
        Project.objects.select_related(
            "created_by",
            "workspace",
        )
        .prefetch_related(
            "roles",
            "members",
            "memberships",
            "memberships__user",
            "memberships__role",
            "workflows",
            "workflows__statuses",
        )
        .aget(id=id)
    )


async def create_project(
    workspace: Workspace,
    created_by: User,
    name: str | None = None,
    description: str | None = None,
) -> Project:
    template = await _get_default_template()
    name = name or fake.catch_phrase()
    description = description or fake.paragraph(nb_sentences=2)
    logo = random.choice(list(PROJECT_LOGOS_DIR.iterdir()))

    with logo.open("rb") as file:
        logo_file = (
            UploadedFile(file=file, name=logo.name)
            if fake.boolean(chance_of_getting_true=constants.PROB_PROJECT_WITH_LOGO)
            else None
        )
        return (
            await projects_services._create_project(
                template=template,
                name=name,
                description=description,
                color=fake.random_int(min=1, max=NUM_COLORS),
                created_by=created_by,
                workspace=workspace,
                logo_file=logo_file,
            )
        )[0]


async def create_project_memberships(project: Project, users: list[User]) -> None:
    # get owner and other roles
    other_roles = [r for r in project.roles.all() if not r.is_owner]
    owner_role = [r for r in project.roles.all() if r.is_owner][0]
    memberships_cache = [
        ProjectMembership(user=project.created_by, project=project, role=owner_role)
    ]

    users_without_creator = [u for u in users if u.id != project.created_by_id]

    # calculate owner (at least 1/3 of the members) and no owner users
    num_owners = random.randint(0, len(users_without_creator) // 3)
    for user in users_without_creator[:num_owners]:
        memberships_cache.append(
            await pj_memberships_repositories.create_project_membership(
                user=user, project=project, role=owner_role
            )
        )

    if other_roles:
        for user in users_without_creator[num_owners:]:
            role = random.choice(other_roles)
            memberships_cache.append(
                await pj_memberships_repositories.create_project_membership(
                    user=user, project=project, role=role
                )
            )
    # hack to fill prefetch cache so that no db refresh is needed to sync memberships
    project._prefetched_objects_cache["memberships"] = memberships_cache
    project._prefetched_objects_cache["members"] = users


async def create_project_membership(user: User, project: Project, role: ProjectRole):
    await pj_memberships_repositories.create_project_membership(
        user=user, project=project, role=role
    )
    await create_project_invitation(
        user=user, project=project, role=role, status=InvitationStatus.ACCEPTED
    )


async def create_project_invitations(project: Project, invitees: list[User]) -> None:
    # add accepted invitations for project memberships
    invitations = [
        ProjectInvitation(
            user=m.user,
            project=project,
            role=m.role,
            email=m.user.email,
            status=InvitationStatus.ACCEPTED,
            invited_by=project.created_by,
        )
        for m in project.memberships.all()
        if m.user_id != project.created_by_id
    ]

    random.shuffle(invitees)

    # get project roles
    roles = list(project.roles.all())

    # add between 0 and 5 pending invitations for registered users
    num_invitees = random.randint(0, 5)
    for user in invitees[:num_invitees]:
        invitations.append(
            ProjectInvitation(
                user=user,
                project=project,
                role=random.choice(roles),
                email=user.email,
                status=InvitationStatus.PENDING,
                invited_by=project.created_by,
            )
        )

    # add 0, 1 or 2 pending invitations for unregistered users
    num_invitees = random.randint(0, 2)
    for i in range(num_invitees):
        invitations.append(
            ProjectInvitation(
                user=None,
                project=project,
                role=random.choice(roles),
                email=f"email-{i}@email.com",
                status=InvitationStatus.PENDING,
                invited_by=project.created_by,
            )
        )

    # create invitations in bulk
    await pj_invitations_repositories.create_invitations(
        ProjectInvitation, objs=invitations
    )


async def create_project_invitation(
    user: User, project: Project, role: ProjectRole, status=InvitationStatus.PENDING
):
    return await ProjectInvitation.objects.acreate(
        user=user, email=user.email, project=project, role=role, status=status
    )


#################################
# STORIES
#################################


async def create_stories(
    project: Project,
    min_stories: int = constants.NUM_STORIES_PER_WORKFLOW[0],
    max_stories: int | None = None,
    with_comments: bool = False,
) -> None:
    num_stories_to_create = fake.random_int(
        min=min_stories,
        max=max_stories or min_stories or constants.NUM_STORIES_PER_WORKFLOW[1],
    )
    members = list(project.members.all())
    workflows = list(project.workflows.all())

    # Create stories
    stories = []
    description_documents = []
    refs = await sync_to_async(get_multiple_new_project_reference_ids)(
        project.id, num_stories_to_create * len(workflows)
    )
    for workflow in workflows:
        statuses = list(workflow.statuses.all())

        for i in range(num_stories_to_create):
            status_index = random.randint(0, len(statuses) - 1)
            story, description_document = await _create_story(
                ref=next(refs),
                status=statuses[status_index],
                created_by=random.choice(members),
                # first N stories will be spaced using offset, others will not (to easily test for edge cases)
                order=DEFAULT_ORDER_OFFSET * (status_index + 1) * i
                if i < DEFAULT_ORDER_OFFSET
                else DEFAULT_ORDER_OFFSET * (status_index + 1) * DEFAULT_ORDER_OFFSET
                + i,
                save=False,
            )
            stories.append(story)
            description_documents.append(description_document)
        await Story.objects.abulk_create(stories)
        await StoryDescriptionDocument.objects.abulk_create(description_documents)

    # Create story assignments and comments
    story_assignments = []
    async for story in Story.objects.select_related().filter(project=project):
        if fake.random_number(digits=2) < constants.PROB_STORY_ASSIGNMENTS.get(
            story.status.name, constants.PROB_STORY_ASSIGNMENTS_DEFAULT
        ):
            # Sometimes we assign all the members
            members_sample = (
                members
                if fake.boolean(chance_of_getting_true=10)
                else fake.random_sample(elements=members)
            )
            for member in members_sample:
                story_assignments.append(
                    StoryAssignment(
                        story=story,
                        user=member,
                        created_at=fake.date_time_between(
                            start_date=story.created_at, tzinfo=timezone.utc
                        ),
                    )
                )

        # Create story comments
        if with_comments:
            await create_story_comments(
                story=story,
                status_name=story.status.name,
                pj_members=members,
            )

    await StoryAssignment.objects.abulk_create(story_assignments)


async def _create_story(
    ref: int,
    status: WorkflowStatus,
    created_by: User,
    order: int,
    title: str | None = None,
    description_binary: str | None = None,
    save: bool = True,
) -> tuple[Story, StoryDescriptionDocument]:
    _title = (
        title
        or fake.text(max_nb_chars=random.choice(constants.STORY_TITLE_MAX_SIZE))[:500]
    )
    description_binary = (
        description_binary
        or b"\x01\xc8\x01\xf2\xe6\x8f\xda\x06\x00\x07\x01\x0edocument-store\x03\nblockGroup\x07\x00\xf2\xe6\x8f\xda\x06\x00\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\x02\x06\x04\x00\xf2\xe6\x8f\xda\x06\x03\x0cazerazerazer(\x00\xf2\xe6\x8f\xda\x06\x02\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x02\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x02\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\x01\x02id\x01w$1166453f-52f7-4dea-af18-245e5d05e9a6\x87\xf2\xe6\x8f\xda\x06\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\x14\x03\x07heading\x07\x00\xf2\xe6\x8f\xda\x06\x15\x06\x04\x00\xf2\xe6\x8f\xda\x06\x16\x08qsdfqdsf(\x00\xf2\xe6\x8f\xda\x06\x15\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x15\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x15\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\x15\x05level\x01}\x01(\x00\xf2\xe6\x8f\xda\x06\x15\x0cisToggleable\x01y(\x00\xf2\xe6\x8f\xda\x06\x14\x02id\x01w$32fb12dd-e776-4831-8dd6-16c96026b313\x87\xf2\xe6\x8f\xda\x06\x14\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06%\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06&\x06\x04\x00\xf2\xe6\x8f\xda\x06'\x0ec'est ma story(\x00\xf2\xe6\x8f\xda\x06&\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06&\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06&\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06%\x02id\x01w$a8d6fe16-3f18-4f71-982c-69ba5732cdc2\x87\xf2\xe6\x8f\xda\x06%\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06:\x03\x05table\x07\x00\xf2\xe6\x8f\xda\x06;\x03\x08tableRow\x07\x00\xf2\xe6\x8f\xda\x06<\x03\ttableCell\x07\x00\xf2\xe6\x8f\xda\x06=\x03\x0etableParagraph\x07\x00\xf2\xe6\x8f\xda\x06>\x06\x04\x00\xf2\xe6\x8f\xda\x06?\x05zazer(\x00\xf2\xe6\x8f\xda\x06=\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06=\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06=\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06=\x07colspan\x01}\x01(\x00\xf2\xe6\x8f\xda\x06=\x07rowspan\x01}\x01\x87\xf2\xe6\x8f\xda\x06=\x03\ttableCell\x07\x00\xf2\xe6\x8f\xda\x06J\x03\x0etableParagraph\x07\x00\xf2\xe6\x8f\xda\x06K\x06\x04\x00\xf2\xe6\x8f\xda\x06L\x04azer(\x00\xf2\xe6\x8f\xda\x06J\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06J\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06J\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06J\x07colspan\x01}\x01(\x00\xf2\xe6\x8f\xda\x06J\x07rowspan\x01}\x01\x87\xf2\xe6\x8f\xda\x06<\x03\x08tableRow\x07\x00\xf2\xe6\x8f\xda\x06V\x03\ttableCell\x07\x00\xf2\xe6\x8f\xda\x06W\x03\x0etableParagraph\x07\x00\xf2\xe6\x8f\xda\x06X\x06\x04\x00\xf2\xe6\x8f\xda\x06Y\x04zaer(\x00\xf2\xe6\x8f\xda\x06W\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06W\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06W\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06W\x07colspan\x01}\x01(\x00\xf2\xe6\x8f\xda\x06W\x07rowspan\x01}\x01\x87\xf2\xe6\x8f\xda\x06W\x03\ttableCell\x07\x00\xf2\xe6\x8f\xda\x06c\x03\x0etableParagraph(\x00\xf2\xe6\x8f\xda\x06c\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06c\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06c\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06c\x07colspan\x01}\x01(\x00\xf2\xe6\x8f\xda\x06c\x07rowspan\x01}\x01\x87\xf2\xe6\x8f\xda\x06V\x03\x08tableRow\x07\x00\xf2\xe6\x8f\xda\x06j\x03\ttableCell\x07\x00\xf2\xe6\x8f\xda\x06k\x03\x0etableParagraph\x07\x00\xf2\xe6\x8f\xda\x06l\x06\x04\x00\xf2\xe6\x8f\xda\x06m\x04azer(\x00\xf2\xe6\x8f\xda\x06k\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06k\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06k\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06k\x07colspan\x01}\x01(\x00\xf2\xe6\x8f\xda\x06k\x07rowspan\x01}\x01\x87\xf2\xe6\x8f\xda\x06k\x03\ttableCell\x07\x00\xf2\xe6\x8f\xda\x06w\x03\x0etableParagraph(\x00\xf2\xe6\x8f\xda\x06w\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06w\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06w\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06w\x07colspan\x01}\x01(\x00\xf2\xe6\x8f\xda\x06w\x07rowspan\x01}\x01(\x00\xf2\xe6\x8f\xda\x06;\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06:\x02id\x01w$4c0b279e-9de7-4667-8dbc-edee05e342e1\x87\xf2\xe6\x8f\xda\x06:\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\x80\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\x81\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\x82\x01\x08azerazer(\x00\xf2\xe6\x8f\xda\x06\x81\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x81\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x81\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\x80\x01\x02id\x01w$2ccaa64b-33fe-4a75-b992-5198531e5dc4\x87\xf2\xe6\x8f\xda\x06\x80\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\x8f\x01\x03\tparagraph(\x00\xf2\xe6\x8f\xda\x06\x90\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x90\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x90\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\x8f\x01\x02id\x01w$7a4b3bb2-8d4a-46d5-afc4-43f25b17c7e9\x87\xf2\xe6\x8f\xda\x06\x8f\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\x95\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\x96\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\x97\x01\x03aze(\x00\xf2\xe6\x8f\xda\x06\x96\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x96\x01\ttextColor\x01w\x06orange(\x00\xf2\xe6\x8f\xda\x06\x96\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\x95\x01\x02id\x01w$fc1482af-5f64-4438-a612-986bbcfd7b43\x87\xf2\xe6\x8f\xda\x06\x95\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\x9f\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\xa0\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\xa1\x01\x01r(\x00\xf2\xe6\x8f\xda\x06\xa0\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xa0\x01\ttextColor\x01w\x05green(\x00\xf2\xe6\x8f\xda\x06\xa0\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\x9f\x01\x02id\x01w$3cbd9ebc-bd6b-4248-bdef-a096cffad5d2\x87\xf2\xe6\x8f\xda\x06\x9f\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xa7\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\xa8\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\xa9\x01\x02az(\x00\xf2\xe6\x8f\xda\x06\xa8\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xa8\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xa8\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xa7\x01\x02id\x01w$2f00a347-ac78-4a47-93dc-78d527ff629e\x87\xf2\xe6\x8f\xda\x06\xa7\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xb0\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\xb1\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\xb2\x01\x02er(\x00\xf2\xe6\x8f\xda\x06\xb1\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xb1\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xb1\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xb0\x01\x02id\x01w$5dfc1eb7-d4a0-4dbd-a9fe-8bfb6b7b2777\x87\xf2\xe6\x8f\xda\x06\xb0\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xb9\x01\x03\tparagraph(\x00\xf2\xe6\x8f\xda\x06\xba\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xba\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xba\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xb9\x01\x02id\x01w$e8e15a81-1a7b-444b-b85c-a3fe65df91e4\x87\xf2\xe6\x8f\xda\x06\xb9\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xbf\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\xc0\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\xc1\x01\x04azer(\x00\xf2\xe6\x8f\xda\x06\xc0\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xc0\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xc0\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xbf\x01\x02id\x01w$7ad4cb1a-11f9-484f-a8f4-840047031782\x87\xf2\xe6\x8f\xda\x06\xbf\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xca\x01\x03\tparagraph(\x00\xf2\xe6\x8f\xda\x06\xcb\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xcb\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xcb\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xca\x01\x02id\x01w$58835732-f4d6-400c-a9be-c73d14822959\x87\xf2\xe6\x8f\xda\x06\xca\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xd0\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\xd1\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\xd2\x01\x03aze(\x00\xf2\xe6\x8f\xda\x06\xd1\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xd1\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xd1\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xd0\x01\x02id\x01w$639c8f05-f455-4ebb-9cb2-d2a80b9bf779\x87\xf2\xe6\x8f\xda\x06\xd0\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xda\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\xdb\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\xdc\x01\x01r(\x00\xf2\xe6\x8f\xda\x06\xdb\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xdb\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xdb\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xda\x01\x02id\x01w$1b083741-979c-446c-b665-4f717f48807e\x87\xf2\xe6\x8f\xda\x06\xda\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xe2\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\xe3\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\xe4\x01\x04zear(\x00\xf2\xe6\x8f\xda\x06\xe3\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xe3\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xe3\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xe2\x01\x02id\x01w$fad89674-19ef-4208-8d57-59c4fafc9562\x87\xf2\xe6\x8f\xda\x06\xe2\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xed\x01\x03\tparagraph(\x00\xf2\xe6\x8f\xda\x06\xee\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xee\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xee\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xed\x01\x02id\x01w$67650f81-0eca-44ad-b0a7-98ab8df54073\x87\xf2\xe6\x8f\xda\x06\xed\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xf3\x01\x03\tparagraph\x07\x00\xf2\xe6\x8f\xda\x06\xf4\x01\x06\x04\x00\xf2\xe6\x8f\xda\x06\xf5\x01\x04zaer(\x00\xf2\xe6\x8f\xda\x06\xf4\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xf4\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xf4\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xf3\x01\x02id\x01w$cbc53186-d7ca-48b0-9fba-bcd532c79807\x87\xf2\xe6\x8f\xda\x06\xf3\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\xfe\x01\x03\tparagraph(\x00\xf2\xe6\x8f\xda\x06\xff\x01\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xff\x01\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\xff\x01\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\xfe\x01\x02id\x01w$d93922cb-6de9-4e86-8326-59752b056cf1\x87\xf2\xe6\x8f\xda\x06\xfe\x01\x03\x0eblockContainer\x07\x00\xf2\xe6\x8f\xda\x06\x84\x02\x03\tparagraph(\x00\xf2\xe6\x8f\xda\x06\x85\x02\x0fbackgroundColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x85\x02\ttextColor\x01w\x07default(\x00\xf2\xe6\x8f\xda\x06\x85\x02\rtextAlignment\x01w\x04left(\x00\xf2\xe6\x8f\xda\x06\x84\x02\x02id\x01w$727a4c8d-9443-4304-9f13-5e20afaafd9c\x00"
    )
    _created_at = fake.date_time_between(start_date="-2y", tzinfo=timezone.utc)

    story = Story(
        ref=ref,
        title=_title,
        order=order,
        created_at=_created_at,
        created_by_id=created_by.id,
        project_id=status.workflow.project_id,
        workflow_id=status.workflow_id,
        status_id=status.id,
    )
    if fake.boolean(chance_of_getting_true=constants.PROB_MODIFIED_STORY):
        story.modified_at = fake.date_time_between(
            start_date=story.created_at, tzinfo=timezone.utc
        )
    description_document = StoryDescriptionDocument(
        story=story, checkpoint=description_binary
    )
    if save:
        await story.asave()
        await description_document.asave()
    return story, description_document


#################################
# COMMENTS
#################################


async def create_story_comments(
    story: Story, status_name: str, pj_members: list[User], text: str | None = None
) -> None:
    story_comments = []
    prob_comments = constants.PROB_STORY_COMMENTS.get(
        status_name, constants.PROB_STORY_COMMENTS_DEFAULT
    )
    if fake.random_number(digits=2) < prob_comments:
        max_comments = constants.PROB_STORY_COMMENTS.get(
            status_name, constants.PROB_STORY_COMMENTS_DEFAULT
        )
        for _ in range(fake.random_int(min=1, max=max_comments)):
            story_comments.append(
                await _create_comment_object(
                    text=text
                    if text
                    else f'[{{"id":"ecef7c0e-8c64-4657-bd5f-642c2b386404","type":"paragraph","props":{{"textColor":"default","backgroundColor":"default","textAlignment":"left"}},"content":[{{"type":"text","text":"{fake.paragraph(nb_sentences=2)}","styles":{{}},"children":[]}}]}}]',
                    created_by=fake.random_element(elements=pj_members),
                    object=story,
                )
            )
    await Comment.objects.abulk_create(story_comments)


@sync_to_async
def _create_comment_object(
    text: str,
    created_by: User,
    object: Model,
    created_at: datetime | None = None,
) -> Comment:
    comment = Comment(
        text=text,
        content_object=object,
        created_by=created_by,
        created_at=(
            created_at
            if created_at
            else fake.date_time_between(
                start_date=object.created_at,  # type: ignore[attr-defined]
                tzinfo=timezone.utc,
                end_date=object.created_at
                + timedelta(days=constants.MAX_DAYS_LAST_COMMENT),  # type: ignore[attr-defined]
            )
        ),
    )

    if fake.boolean(chance_of_getting_true=constants.PROB_MODIFIED_COMMENT):
        comment.modified_at = fake.date_time_between(
            start_date=comment.created_at, tzinfo=timezone.utc
        )

    if fake.boolean(chance_of_getting_true=constants.PROB_DELETED_COMMENT):
        comment.text = ""
        comment.deleted_at = fake.date_time_between(
            start_date=comment.modified_at or comment.created_at, tzinfo=timezone.utc
        )
        comment.deleted_by = comment.created_by

    return comment
