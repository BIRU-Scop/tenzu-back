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

from pydantic import (
    StringConstraints,
    conint,
)
from typing_extensions import Annotated

from commons.utils.colors import NUM_COLORS
from commons.validators import BaseValidatorSchema


class CreateProjectValidator(BaseValidatorSchema):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]  # type: ignore
    description: str | None = None  # type: ignore
    color: conint(gt=0, le=NUM_COLORS) | None = None  # type: ignore


class UpdateProjectValidator(BaseValidatorSchema):
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ] = None
    description: str = None
