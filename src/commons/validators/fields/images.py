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

from typing import Annotated, Literal

from ninja import UploadedFile
from pydantic import BeforeValidator, PlainValidator

from commons.utils.images import valid_image_content, valid_image_content_type
from commons.validators.fields.text import convert_empty_str_to_none


def validate_image(image: UploadedFile) -> UploadedFile:
    if image:
        if not valid_image_content_type(image):
            raise ValueError("Invalid image content type")
        if not valid_image_content(image):
            raise ValueError("Invalid image content")
    return image


# Need to add the JsonSchema because of the PlainValidator
# (https://docs.pydantic.dev/latest/concepts/json_schema/#withjsonschema-annotation)
ImageField = Annotated[
    UploadedFile,
    BeforeValidator(
        convert_empty_str_to_none, json_schema_input_type=UploadedFile | Literal[""]
    ),
    PlainValidator(validate_image, json_schema_input_type=UploadedFile),
]
