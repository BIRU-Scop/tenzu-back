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


from pycrdt import Doc, Text, TransactionEvent

TEXT_NAME = "description"
EMPTY_UPDATE = b"\x00\x00"


def make_text_updates(*chunks: str) -> list[bytes]:
    doc = Doc()
    text = doc.get(TEXT_NAME, type=Text)
    updates: list[bytes] = []

    def collect(event: TransactionEvent) -> None:
        updates.append(event.update)

    doc.observe(collect)
    for chunk in chunks:
        text += chunk
    return updates


HELLO_UPDATE, WORLD_UPDATE = make_text_updates("Hello", " world")


def make_concurrent_text_updates(*chunks: str) -> list[bytes]:
    updates: list[bytes] = []
    for rank, chunk in enumerate(chunks, start=1):
        doc = Doc(client_id=rank)
        text = doc.get(TEXT_NAME, type=Text)
        doc.observe(lambda event: updates.append(event.update))
        text += chunk
    return updates


def read_text(state: bytes) -> str:
    doc = Doc()
    doc.apply_update(state)
    return str(doc.get(TEXT_NAME, type=Text))
