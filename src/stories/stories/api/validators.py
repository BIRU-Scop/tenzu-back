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

from typing import Any, List, Literal, Self

from pydantic import Field, StringConstraints, field_validator, model_validator
from pydantic.types import PositiveInt, constr
from typing_extensions import Annotated

from commons.validators import B64UUID, BaseValidatorSchema

Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class CreateStoryValidator(BaseValidatorSchema):
    title: Title
    status_id: B64UUID


class UpdateStoryValidator(BaseValidatorSchema):
    version: PositiveInt
    title: Title = ""
    status_id: B64UUID | None = None
    workflow_id: B64UUID | None = None
    blocked: bool = False
    blocked_reason: constr(strip_whitespace=True, max_length=1000) = ""

    @model_validator(mode="after")
    def status_or_workflow(self) -> Self:
        if self.status_id and self.workflow_id:
            raise ValueError("It's not allowed to update both the status and workflow")
        return self


class ReorderValidator(BaseValidatorSchema):
    place: Literal["before", "after"]
    ref: int


class ReorderStoriesValidator(BaseValidatorSchema):
    status_id: B64UUID
    stories: Annotated[List[int], Field(min_length=1)]  # type: ignore[valid-type]
    reorder: ReorderValidator | None = None

    @field_validator("stories")
    @classmethod
    def return_unique_stories(cls, v: list[int]) -> list[int]:
        """
        If there are some stories references repeated, ignore them,
        but keep the original order. Example:
        v = [1, 1, 9, 1, 9, 6, 9, 7]
        return [1, 9, 6, 7]
        """
        return sorted(set(v), key=v.index)

    def get_reorder_dict(self) -> dict[str, Any]:
        return self.model_dump()["reorder"]
