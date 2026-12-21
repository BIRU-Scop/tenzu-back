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
from datetime import datetime
from typing import Annotated
from urllib.parse import urljoin
from uuid import UUID

from django.conf import settings
from django.urls import reverse_lazy
from pydantic import AnyHttpUrl, BeforeValidator, PlainSerializer
from pydantic.json_schema import WithJsonSchema

from commons.utils.strings import dict_to_camel
from commons.utils.url import get_absolute_url
from commons.utils.uuid import encode_uuid_to_b64str

UUIDB64 = Annotated[
    UUID,
    PlainSerializer(encode_uuid_to_b64str, return_type=str),
    WithJsonSchema({"type": "string", "example": "6JgsbGyoEe2VExhWgGrI2w"}),
]


FileField = Annotated[
    AnyHttpUrl,
    BeforeValidator(get_absolute_url),
    PlainSerializer(str, return_type=str, when_used="unless-none"),
]


def build_file_url(
    url_name: str,
    id_kwarg: str,
    obj_id: UUID | str,
    use_with_cache: bool,
    modified_at: datetime | None = None,
) -> str:
    return urljoin(
        str(settings.BACKEND_URL),
        str(
            reverse_lazy(
                f"api-{settings.API_VERSION}:{url_name}",
                kwargs={
                    id_kwarg: encode_uuid_to_b64str(obj_id)
                    if isinstance(obj_id, UUID)
                    else obj_id
                },
                query={"last_mod": modified_at.timestamp() if modified_at else ""}
                if use_with_cache
                else None,
            )
        ),
    )


CamelizeDict = Annotated[
    dict,
    PlainSerializer(dict_to_camel, return_type=dict),
]
