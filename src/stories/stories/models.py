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

from django.db import models
from django.db.models import Q

from attachments.mixins import RelatedAttachmentsMixin
from base.db.models import BaseDBManager, BaseDBModel
from base.db.models.mixins import (
    CreatedAtMetaInfoMixin,
    CreatedMetaInfoMixin,
    ModifiedAtMetaInfoMixin,
    TitleUpdatedMetaInfoMixin,
)
from base.occ.models import VersionedMixin
from comments.mixins import RelatedCommentsMixin
from commons.utils.ordering import OrderedMixin
from projects.references.mixins import ProjectReferenceMixin


class Story(
    BaseDBModel,
    ProjectReferenceMixin,
    VersionedMixin,
    OrderedMixin,
    CreatedMetaInfoMixin,
    ModifiedAtMetaInfoMixin,
    TitleUpdatedMetaInfoMixin,
    RelatedAttachmentsMixin,
    RelatedCommentsMixin,
):
    title = models.CharField(
        max_length=500, null=False, blank=False, verbose_name="title"
    )
    project = models.ForeignKey(
        "projects.Project",
        null=False,
        blank=False,
        related_name="stories",
        on_delete=models.CASCADE,
        verbose_name="project",
    )
    workflow = models.ForeignKey(
        "workflows.Workflow",
        null=False,
        blank=False,
        related_name="stories",
        on_delete=models.CASCADE,
        verbose_name="workflow",
    )
    status = models.ForeignKey(
        "workflows.WorkflowStatus",
        null=False,
        blank=False,
        related_name="stories",
        on_delete=models.CASCADE,
        verbose_name="status",
    )
    assignees = models.ManyToManyField(
        "users.User",
        related_name="stories",
        through="stories_assignments.StoryAssignment",
        through_fields=("story", "user"),
        verbose_name="assignees",
    )
    tags = models.ManyToManyField(
        "stories_tags.StoryTag",
        related_name="stories",
        through="stories_tags.StoryTagAssignment",
        through_fields=("story", "tag"),
        verbose_name="tags",
    )
    blocked = models.BooleanField(null=False, blank=True, default=False)
    blocked_reason = models.TextField(null=False, blank=True, default="")

    class Meta:
        verbose_name = "story"
        verbose_name_plural = "stories"
        constraints = ProjectReferenceMixin.Meta.constraints
        indexes = ProjectReferenceMixin.Meta.indexes
        ordering = ["project", "workflow", "order"]

    def __str__(self) -> str:
        return f"#{self.ref} {self.title}"

    def __repr__(self) -> str:
        return f"<Story #{self.ref}>"


class StoryDescriptionDocument(models.Model):
    objects = BaseDBManager()

    story = models.OneToOneField(
        "stories.Story",
        primary_key=True,
        on_delete=models.CASCADE,
        related_name="description_document",
        verbose_name="story",
    )
    checkpoint = models.BinaryField(default=b"", verbose_name="checkpoint")

    class Meta:
        verbose_name = "story description document"
        verbose_name_plural = "story description documents"

    def __str__(self) -> str:
        return f"description document of story {self.story_id}"

    def __repr__(self) -> str:
        return f"<StoryDescriptionDocument {self.story_id}>"


class StoryDescriptionUpdate(CreatedAtMetaInfoMixin, models.Model):
    objects = BaseDBManager()

    story = models.ForeignKey(
        "stories.Story",
        on_delete=models.CASCADE,
        related_name="description_updates",
        verbose_name="story",
    )
    update = models.BinaryField(verbose_name="update")

    class Meta:
        verbose_name = "story description update"
        verbose_name_plural = "story description updates"
        constraints = [
            models.CheckConstraint(
                condition=~Q(update=b""),
                name="%(app_label)s_%(class)s_update_not_empty",
            ),
        ]

    def __str__(self) -> str:
        return f"description update {self.id} of story {self.story_id}"

    def __repr__(self) -> str:
        return f"<StoryDescriptionUpdate {self.id}>"
