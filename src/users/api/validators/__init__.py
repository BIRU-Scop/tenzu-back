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

from django.conf import settings
from pydantic import Field, StrictBool, StringConstraints, field_validator
from typing_extensions import Annotated

from commons.utils.colors import NUM_COLORS
from commons.validators import BaseValidatorSchema, LanguageCode, check_not_empty
from commons.validators.fields.emails import LowerEmailStr
from users.api.validators.mixins import PasswordMixin

#####################################################################
# User
#####################################################################

FullName = Annotated[str, StringConstraints(max_length=50)]


def check_email_in_domain(v: str) -> str:
    if not settings.ACCOUNT.USER_EMAIL_ALLOWED_DOMAINS:
        return v

    domain = v.split("@")[1]
    if domain not in settings.ACCOUNT.USER_EMAIL_ALLOWED_DOMAINS:
        raise ValueError("Email domain not allowed")
    return v


class SendVerifyUserValidator(BaseValidatorSchema):
    email: LowerEmailStr
    project_invitation_token: str | None = None
    workspace_invitation_token: str | None = None
    accept_project_invitation: StrictBool = True
    accept_workspace_invitation: StrictBool = True

    @field_validator("email")
    @classmethod
    def check_not_empty(cls, v: str) -> str:
        return check_not_empty(v)

    @field_validator("email")
    @classmethod
    def check_email_in_domain(cls, v: str) -> str:
        return check_email_in_domain(v)


class CreateUserValidator(PasswordMixin, SendVerifyUserValidator):
    full_name: FullName  # type: ignore
    accept_terms_of_service: StrictBool
    accept_privacy_policy: StrictBool
    color: Annotated[int, Field(gt=0, le=NUM_COLORS)] | None = None  # type: ignore
    lang: LanguageCode | None = None

    @field_validator("email", "full_name")
    @classmethod
    def check_not_empty(cls, v: str) -> str:
        return check_not_empty(v)

    @field_validator("accept_terms_of_service", "accept_privacy_policy")
    @classmethod
    def check_accept_terms(cls, v: bool) -> bool:
        if v is False and settings.REQUIRED_TERMS:
            raise ValueError("User has to accept legal terms")
        return v


class UpdateUserValidator(BaseValidatorSchema):
    full_name: FullName | None = None
    lang: LanguageCode | None = None
    password: str | None = None
    auto_save_message_is_read: bool | None = None

    @field_validator("full_name", "lang", "password", mode="before")
    @classmethod
    def check_not_empty(cls, v: str) -> str:
        return check_not_empty(v)


class VerifyTokenValidator(BaseValidatorSchema):
    token: str


#####################################################################
# Reset Password
#####################################################################


class RequestResetPasswordValidator(BaseValidatorSchema):
    email: LowerEmailStr


class ResetPasswordValidator(PasswordMixin, BaseValidatorSchema):
    pass
