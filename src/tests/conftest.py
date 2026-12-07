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
import contextlib
import os
from unittest import mock
from unittest.mock import patch

import pytest
from django.db import connections

# import pytest_asyncio
from .fixtures import *  # noqa

# /!\ If you are using TransactionalTestCase (using "pytest.mark.django_db(transaction=True)" or "transactional_db" fixture)
# initial data loaded in migrations will NOT be available (see https://docs.djangoproject.com/en/5.2/topics/testing/overview/#rollback-emulation)
# If you need data migration in your test (like the ProjectTemplate instance required by "project_template" fixture)
# Either use simple TestCase if you can, or add the "serialized_rollback=True" argument to pytest.mark.django_db
# or the "django_db_serialized_rollback" fixture to make migrated data available in your tests


#
# Manage slow tests
#
def pytest_addoption(parser):
    parser.addoption(
        "--slow_only", action="store_true", default=False, help="run slow tests only"
    )

    parser.addoption(
        "--fast_only", action="store_true", default=False, help="exclude slow tests"
    )


def _is_parallel_run():
    # detect if we are using pytest-xdist parallel mode
    return os.environ.get("PYTEST_XDIST_WORKER", None) is not None


def pytest_collection_modifyitems(config, items):
    def handle_filtering_options():
        if config.getoption("--slow_only"):
            skip = pytest.mark.skip(reason="only execute slow test")
            for item in items:
                # Only those with django_db(transaction=True or serialized_rollback=True)
                if "django_db" not in item.keywords:
                    item.add_marker(skip)
                else:
                    for marker in item.iter_markers(name="django_db"):
                        if not marker.kwargs.get(
                            "transaction", False
                        ) and not marker.kwargs.get("serialized_rollback", False):
                            item.add_marker(skip)
                            break
        elif config.getoption("--fast_only"):
            skip = pytest.mark.skip(reason="exclude slow test")
            for item in items:
                # Exclude those with django_db(transaction=True or serialized_rollback=True)
                for marker in item.iter_markers(name="django_db"):
                    if marker.kwargs.get("transaction", False) or marker.kwargs.get(
                        "serialized_rollback", False
                    ):
                        item.add_marker(skip)
                        break

    handle_filtering_options()

    parallel_run = _is_parallel_run()

    # make every tests using db with transaction=True but not serialized_rollback=True
    # run at the end, otherwise you'll get flaky tests with IntegrityError: duplicate key because
    # serialised data are loaded once by post_migrate on teardown of a test with serialized_rollback=False
    # and a second time by serialised data when serialized_rollback=True
    # see https://code.djangoproject.com/ticket/36429
    def transactional_attr_order(item):
        marker = item.get_closest_marker("django_db")
        if marker:
            if parallel_run:
                # mark all test using the db as flaky, as running them in parallel with pytest-xdist can cause db concurrency issue
                item.add_marker(pytest.mark.flaky(only_rerun=["AssertionError"]))
            if marker.kwargs.get("transaction", False) and not marker.kwargs.get(
                "serialized_rollback", False
            ):
                return 1
        return 0

    items.sort(key=transactional_attr_order)
