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


from configurations.conf import settings
from tests.utils import factories as f
from users import serializers

#######################################################
# UserAvatarMixin
#######################################################


def test_user_avatar_mixin_serializer_with_avatar():
    user = f.build_user(avatar=f.build_image_file())

    data = serializers.UserAvatarBaseSerializer.model_validate(user)

    assert str(data.avatar).startswith(str(settings.BACKEND_URL))

    data = serializers.UserAvatarBaseSerializer(
        **{"avatar": user.avatar, "id": user.id}
    )

    assert str(data.avatar).startswith(str(settings.BACKEND_URL))


def test_user_avatar_mixin_serializer_without_avatar():
    data = serializers.UserAvatarBaseSerializer(avatar=None)

    assert data.avatar is None
