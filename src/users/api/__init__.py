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
from pathlib import Path as PathlibPath
from typing import Literal
from uuid import UUID

from asgiref.sync import sync_to_async
from django.conf import settings
from django.http import FileResponse
from django.views.decorators.cache import cache_control
from ninja import File, Form, Path, Router, Status
from ninja.decorators import decorate_view

from base.serializers import BaseDataSchema
from commons.exceptions import api as ex
from commons.exceptions.api.errors import (
    ERROR_RESPONSE_400,
    ERROR_RESPONSE_401,
    ERROR_RESPONSE_403,
    ERROR_RESPONSE_404,
    ERROR_RESPONSE_422,
)
from commons.utils.files import iterfile
from commons.utils.images import ImageSizeFormat
from commons.validators import B64UUID
from commons.validators.fields.images import ImageField
from configurations.conf.auth import LDAPActivation
from ninja_jwt.schema import TokenObtainPairOutputSchema
from ninja_jwt.tokens import RefreshToken
from permissions import check_permissions
from users import services as users_services
from users.api.validators import (
    CreateUserValidator,
    RequestResetPasswordValidator,
    ResetPasswordValidator,
    SendVerifyUserValidator,
    UpdateUserValidator,
    VerifyTokenValidator,
)
from users.models import User
from users.permissions import UserPermissionsCheck
from users.serializers import (
    UserDeleteInfoSerializer,
    UserSerializer,
    VerificationInfoSerializer,
)

users_router = Router()


#####################################################################
# create user
#####################################################################


@users_router.post(
    "/users",
    url_name="users.create",
    summary="Sign up user",
    by_alias=True,
    auth=None,
    response={
        200: BaseDataSchema[UserSerializer],
        400: ERROR_RESPONSE_400,
        403: ERROR_RESPONSE_403,
        422: ERROR_RESPONSE_422,
    },
)
async def create_user(request, form: CreateUserValidator) -> User:
    """
    Create new user, which is not yet verified.
    """
    if settings.AUTH_LDAP_ACTIVATION == LDAPActivation.ONLY_USE:
        raise ex.ForbiddenError(
            "Can only use LDAP to authenticate, cannot create new users"
        )
    return await users_services.create_user(
        email=form.email,
        full_name=form.full_name,
        color=form.color,
        password=form.password,
        lang=form.lang,
        project_invitation_token=form.project_invitation_token,
        accept_project_invitation=form.accept_project_invitation,
        workspace_invitation_token=form.workspace_invitation_token,
        accept_workspace_invitation=form.accept_workspace_invitation,
        accepted_terms=form.accept_terms_of_service and form.accept_privacy_policy,
    )


@users_router.post(
    "/users/resend-verification",
    url_name="users.resend_verification",
    summary="Resend verification email to unverified user",
    response={
        200: None,
        400: ERROR_RESPONSE_400,
        403: ERROR_RESPONSE_403,
        422: ERROR_RESPONSE_422,
    },
    by_alias=True,
    auth=None,
)
async def resend_verification(
    request, form: SendVerifyUserValidator
) -> VerificationInfoSerializer:
    """
    Resend verification email if the user exists and is not yet verified
    """
    if settings.AUTH_LDAP_ACTIVATION == LDAPActivation.ONLY_USE:
        raise ex.ForbiddenError(
            "Can only use LDAP to authenticate, cannot send verification to new users"
        )
    return await users_services.resend_verification(
        email=form.email,
        project_invitation_token=form.project_invitation_token,
        accept_project_invitation=form.accept_project_invitation,
        workspace_invitation_token=form.workspace_invitation_token,
        accept_workspace_invitation=form.accept_workspace_invitation,
    )


#####################################################################
# create user verify
#####################################################################


@users_router.post(
    "/users/verify",
    url_name="users.verify",
    summary="Verify the account of a new signup user",
    response={
        200: VerificationInfoSerializer,
        400: ERROR_RESPONSE_400,
        422: ERROR_RESPONSE_422,
    },
    by_alias=True,
    auth=None,
)
async def verify_user(
    request, form: VerifyTokenValidator
) -> VerificationInfoSerializer:
    """
    Verify the account of a new signup user.
    """
    return await users_services.verify_user_from_token(token=form.token)


#####################################################################
# get user
#####################################################################


@users_router.get(
    "/users/me",
    url_name="user.get.me",
    summary="Get authenticated user",
    response=BaseDataSchema[UserSerializer],
    by_alias=True,
)
async def get_current_user(request) -> User:
    """
    Get the current authenticated user (according to the auth token in the request headers).
    """
    await check_permissions(
        permissions=UserPermissionsCheck.ACCESS_SELF.value, user=request.user
    )

    return request.user


@users_router.get(
    "/users/{user_id}/avatar",
    url_name="user.get.avatar",
    summary="Get user avatar",
    response={
        # FileResponse is not supported by django ninja swagger generation
        # As presented in the documentation, type the result as str
        # https://django-ninja.dev/guides/response/#filefield-and-imagefield
        200: str | None,
        403: ERROR_RESPONSE_403,
        404: ERROR_RESPONSE_404,
        422: ERROR_RESPONSE_422,
    },
    by_alias=True,
)
@decorate_view(cache_control(private=True, max_age=31536000, immutable=True))
async def get_user_avatar(
    request,
    user_id: Path[B64UUID],
    last_mod: float | Literal[""],
    format: ImageSizeFormat = "small",
) -> FileResponse | None:
    """
    Get user avatar by user id.
    last_mod is used for caching purpose
    """

    user = await get_user_or_404(user_id)
    await check_permissions(
        permissions=UserPermissionsCheck.VIEW.value, user=request.user, obj=user
    )
    if not user.avatar:
        raise ex.NotFoundError("User has no avatar")

    file = await users_services.get_avatar(user, format)
    if file is None:
        return file

    response = FileResponse(
        iterfile(file, mode="rb"),
        as_attachment=True,
        filename=PathlibPath(file.name).name,
    )
    return response


#####################################################################
# update user
#####################################################################


@users_router.put(
    "/users/me",
    url_name="user.update.me",
    summary="Update authenticated user",
    response={
        200: BaseDataSchema[UserSerializer],
        400: ERROR_RESPONSE_400,
        401: ERROR_RESPONSE_401,
        403: ERROR_RESPONSE_403,
        422: ERROR_RESPONSE_422,
    },
    by_alias=True,
)
async def update_current_user(
    request,
    form: Form[UpdateUserValidator],
    avatar: File[(ImageField, {"max_length": settings.IMAGES.MAX_UPLOAD_FILE_SIZE})]
    | None = File(None),
) -> User:
    """
    Update the current authenticated user (according to the auth token in the request headers).
    """
    await check_permissions(
        permissions=UserPermissionsCheck.ACCESS_SELF.value, user=request.user
    )
    if settings.AUTH_LDAP_ACTIVATION == LDAPActivation.ONLY_USE:
        if form.password is not None:
            raise ex.ForbiddenError(
                "Can only use LDAP to authenticate, cannot change password"
            )

    values = form.model_dump(exclude_unset=True, exclude={"password"})
    # if a file is present, we need to assign it
    # this is the only way to differentiate whether logo is None because it is unset or because it was removed
    if "avatar" in request.POST or "avatar" in request.FILES:
        values["avatar"] = avatar
    return await users_services.update_user(
        user=request.user, password=form.password, values=values
    )


#####################################################################
# delete user
#####################################################################


@users_router.delete(
    "/users/me",
    url_name="user.delete.me",
    summary="Delete user",
    response={204: None, 400: ERROR_RESPONSE_400, 401: ERROR_RESPONSE_401},
    by_alias=True,
)
async def delete_current_user(request) -> Status[None]:
    """
    Delete a user.

    In this endpoint:
    - All workspaces where the user is the only workspace member are deleted (cascade)
    - All projects where the user is the only project member are deleted (cascade)
    - If there are any workspace or project with other members where user is the only owner
      an error is raised and the deletion is cancelled
    - All memberships related with this user in workspaces and projects are deleted
    - All invitations related with this user in workspaces and projects are deleted
    - User is deleted
    """
    await check_permissions(
        permissions=UserPermissionsCheck.ACCESS_SELF.value, user=request.user
    )

    await users_services.delete_user(user=request.user)
    return Status(204, None)


#####################################################################
# delete info user
#####################################################################


@users_router.get(
    "/users/me/delete-info",
    url_name="user.me.delete-info",
    summary="Get user delete info",
    response={200: UserDeleteInfoSerializer, 401: ERROR_RESPONSE_401},
    by_alias=True,
)
async def get_current_user_delete_info(request) -> UserDeleteInfoSerializer:
    """
    Get some info before deleting a user.

    This endpoint returns:
    - A list of workspaces where the user is the only workspace member and the workspace has projects
    - A list projects where the user is the only project owner and is not the only workspace member
    or is not workspace member
    """
    await check_permissions(
        permissions=UserPermissionsCheck.ACCESS_SELF.value, user=request.user
    )

    return await users_services.get_user_delete_info(user=request.user)


#####################################################################
# reset user password
#####################################################################


@users_router.post(
    "/users/reset-password",
    url_name="users.reset-password-request",
    summary="Request a user password reset",
    response={200: bool, 422: ERROR_RESPONSE_422},
    by_alias=True,
    auth=None,
)
async def request_reset_password(request, form: RequestResetPasswordValidator) -> bool:
    """
    Request a user password reset.
    """
    await users_services.request_reset_password(email=form.email)
    return True


#####################################################################
# reset user password verify
#####################################################################


@users_router.get(
    "/users/reset-password/{token}/verify",
    url_name="users.reset-password-verify",
    summary="Verify reset password token",
    response={200: bool, 400: ERROR_RESPONSE_400, 422: ERROR_RESPONSE_422},
    by_alias=True,
    auth=None,
)
async def verify_reset_password_token(request, token: str) -> bool:
    """
    Verify reset password token
    """
    return await users_services.verify_reset_password_token(token=token)


@users_router.post(
    "/users/reset-password/{token}",
    url_name="users.reset-password-change",
    summary="Reset user password",
    response={
        200: TokenObtainPairOutputSchema,
        400: ERROR_RESPONSE_400,
        422: ERROR_RESPONSE_422,
    },
    by_alias=True,
    auth=None,
)
async def reset_password(
    request,
    token: str,
    form: ResetPasswordValidator,
) -> TokenObtainPairOutputSchema:
    """
    Reset user password
    """
    user = await users_services.reset_password(token=token, password=form.password)

    refresh: RefreshToken = await sync_to_async(RefreshToken.for_user)(user)
    username_field = User.USERNAME_FIELD

    return TokenObtainPairOutputSchema(
        access=str(refresh.access_token),
        refresh=str(refresh),
        **{username_field: getattr(user, username_field)},
    )


##########################################################
# misc get user or 404
##########################################################


async def get_user_or_404(user_id: UUID) -> User:
    try:
        user = await users_services.get_user(user_id=user_id)
    except User.DoesNotExist as e:
        raise ex.NotFoundError("User does not exist") from e

    return user
