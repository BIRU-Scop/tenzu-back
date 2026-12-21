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
from typing import Annotated
from uuid import uuid1

import pytest
from pydantic import AfterValidator, BaseModel, ValidationError

from base.serializers import BaseSchema
from commons.utils.uuid import encode_uuid_to_b64str
from commons.validators import (
    B64UUID,
    BaseValidatorSchema,
    LanguageCode,
    LowerEmailStr,
    StrNotEmpty,
    UniqueInListValidator,
)
from commons.validators.fields.images import ImageField
from tests.utils import factories as f
from tests.utils.utils import check_validation_errors

#########################################################
# LanguageCode
#########################################################


class LanguageCodeModel(BaseValidatorSchema):
    x: LanguageCode


def test_language_code_with_valid_value():
    m = LanguageCodeModel(x="en-us")

    assert m.x == "en-us"


@pytest.mark.parametrize(
    "value",
    ["invalid", "en_us", "", None],
)
def test_language_code_with_invalid_value(value):
    with pytest.raises(ValidationError):
        LanguageCodeModel(x=value)


#########################################################
# StrNotEmpty
#########################################################


class StrNotEmptyModel(BaseValidatorSchema):
    x: StrNotEmpty


def test_str_not_empty_with_valid_value():
    assert StrNotEmptyModel(x="a").x == "a"


@pytest.mark.parametrize(
    "value",
    ["", "   ", None],
)
def test_str_not_empty_with_invalid_value(value):
    with pytest.raises(ValidationError):
        StrNotEmptyModel(x=value)


#########################################################
# B64UUID
#########################################################


class B64UUIDModel(BaseValidatorSchema):
    x: B64UUID


def test_b64uuid_with_valid_value():
    uuid = uuid1()

    m = B64UUIDModel(x=encode_uuid_to_b64str(uuid))

    assert m.x == uuid


@pytest.mark.parametrize(
    "value",
    ["invalid", "AAAshort", "AAAAAAAAAAAAAAAAAAAAAAAAlong", "", None],
)
def test_b64uuid_with_invalid_value(value):
    with pytest.raises(ValidationError):
        B64UUIDModel(x=value)


#########################################################
# UniqueInListValidator
#########################################################


class ObjectWithName(BaseModel):
    name: str | None


UniqueNameList = Annotated[
    list[ObjectWithName],
    AfterValidator(UniqueInListValidator("name")),
]


UniqueNameOrNoneList = Annotated[
    list[ObjectWithName],
    AfterValidator(UniqueInListValidator("name", ignore_none=True)),
]


class TestModel(BaseValidatorSchema):
    x: UniqueNameList = []
    y: UniqueNameOrNoneList = []


def test_unique_in_list_with_valid_values():
    names_list = [
        ObjectWithName(name="name0"),
        ObjectWithName(name="name1"),
        ObjectWithName(name="name2"),
        ObjectWithName(name="name3"),
    ]
    TestModel(x=names_list, y=names_list)


def test_unique_in_list_with_invalid_values():
    names_list = [
        ObjectWithName(name="name0"),
        ObjectWithName(name="name1"),
        ObjectWithName(name="name0"),
        ObjectWithName(name="name3"),
    ]
    with pytest.raises(ValidationError):
        TestModel(x=names_list)
    with pytest.raises(ValidationError):
        TestModel(y=names_list)


def test_unique_in_list_with_none_values():
    names_list = [
        ObjectWithName(name=None),
        ObjectWithName(name="name1"),
        ObjectWithName(name=None),
        ObjectWithName(name="name3"),
    ]
    with pytest.raises(ValidationError):
        TestModel(x=names_list)
    TestModel(y=names_list)


#########################################################
# Email
#########################################################


class LowerEmailStrModel(BaseValidatorSchema):
    x: LowerEmailStr


def test_lower_case():
    email = "1uSEr@tenZu.demo"

    m = LowerEmailStrModel(x=email)

    assert m.x == "1user@tenzu.demo"


#########################################################
# Image
#########################################################


class ImageValidator(BaseSchema):
    image: ImageField | None


def test_validate_image_content_type():
    image = f.build_string_uploadfile()

    with pytest.raises(ValidationError) as validations_errors:
        # noinspection PyArgumentList
        ImageValidator(image=image)

    expected_error_fields = [
        "image",
    ]
    expected_error_messages = [
        "Value error, Invalid image content type",
    ]
    check_validation_errors(
        validations_errors, expected_error_fields, expected_error_messages
    )


def test_validate_image_content():
    image = f.build_string_uploadfile(content_type="image/png")

    with pytest.raises(ValidationError) as validations_errors:
        # noinspection PyArgumentList
        ImageValidator(image=image)

    expected_error_fields = ["image"]
    expected_error_messages = ["Value error, Invalid image content"]
    check_validation_errors(
        validations_errors, expected_error_fields, expected_error_messages
    )


def test_validate_image_empty():
    image = ""

    # noinspection PyArgumentList
    ImageValidator(image=image)
