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


from asgiref.sync import sync_to_async

from import_export.models import ImportationStatus, ProjectImportationType
from import_export.serializers.taiga import _TaigaUserStory
from ninja_jwt.utils import aware_utcnow

from .base import Factory, factory

# IMPORTATION


class ProjectImportationFactory(Factory):
    status = ImportationStatus.PENDING
    origin_type = ProjectImportationType.TAIGA
    source = factory.django.FileField(format="json")
    created_by = factory.SubFactory("tests.utils.factories.UserFactory")
    workspace = factory.SubFactory(
        "tests.utils.factories.WorkspaceFactory",
        created_by=factory.SelfAttribute("..created_by"),
    )
    project = factory.SubFactory(
        "tests.utils.factories.ProjectFactory",
        created_by=factory.SelfAttribute("..created_by"),
        workspace=factory.SelfAttribute("..workspace"),
    )
    extra_data = factory.LazyFunction(lambda: {})

    class Meta:
        model = "import_export.ProjectImportation"


@sync_to_async
def create_project_importation(**kwargs):
    return ProjectImportationFactory.create(**kwargs)


def build_project_importation(**kwargs):
    return ProjectImportationFactory.build(**kwargs)


def build_taiga_user_story(**kwargs) -> _TaigaUserStory:
    return _TaigaUserStory.model_construct(
        **{
            **dict(
                assigned_to=None,
                assigned_users=[],
                owner=None,
                subject="Test title1",
                description="",
                swimlane=None,
                status="Status name",
                kanban_order=1,
                created_date=aware_utcnow(),
                modified_date=None,
                version=1,
                attachments=[],
                history=[],
                tags=[],
                is_blocked=False,
                blocked_note="",
            ),
            **kwargs,
        }
    )
