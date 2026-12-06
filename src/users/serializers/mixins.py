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


from base.serializers import BaseSchema, FileField
from base.serializers.fields import build_file_url


class UserAvatarBaseSerializer(BaseSchema):
    avatar: FileField | None = None

    @staticmethod
    def resolve_avatar(obj):
        if isinstance(obj, BaseSchema):
            return obj.avatar
        if isinstance(obj, dict):
            avatar = obj.get("avatar")
            obj_id = obj.get("id")
            obj_mod = obj.get("modified_at")
        else:
            avatar = obj.avatar
            obj_id = obj.id
            obj_mod = obj.modified_at
        if not avatar:
            return avatar
        return build_file_url(
            url_name="user.get.avatar",
            id_kwarg="user_id",
            obj_id=obj_id,
            use_with_cache=True,
            modified_at=obj_mod,
        )
