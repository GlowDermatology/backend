"""Hero slide pictures (admin contract §2.22): queue one, make it in the worker, use it for the slide.

A hero picture job is a :class:`SceneJob` of kind ``hero`` with no source image: its ``inputs`` name the
slide, the shape (``desktop`` 5:4 or ``mobile`` 4:5), the layout the picture is composed for and the product
photo used with its SHA-256 (a photo replaced meanwhile fails the job, as a product scene does). It shares
the scenes' switches, budgets, daily limit, worker queue (one scene at a time) and review window. One picture
of a shape waits per slide: a second start returns the one still being made.

The picture is made by :mod:`.hero`: the product's own pixels, never redrawn, in a scene with one part of the
frame kept calm for the slide's text. Nothing is put on the slide by the job: staff look at the result and
:func:`use_for_slide` stores it as the slide's draft picture (``catalog.hero.set_picture``, the same checks as
an upload), which still needs «publish» to reach the website. So a result that comes late can never overwrite
what staff chose meanwhile.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from django.core.files.base import ContentFile
from django.db import transaction
from rest_framework.exceptions import ValidationError

from glowderma.assistant import topics
from glowderma.assistant.models import ACTIVE_SCENE_STATES, SceneJob, SceneTemplate
from glowderma.assistant.scenes import banner, hero, pipeline, prompts
from glowderma.assistant.scenes import services as scenes
from glowderma.catalog import hero as catalog_hero
from glowderma.catalog.models import HeroSlide, HeroSlideContent, ProductImage
from glowderma.core import audit, compose, enums, outbox, timeutils
from glowderma.core.api.exceptions import field_error
from glowderma.integrations.llm.ports import LLMError
from glowderma.integrations.vault.ports import VaultError

logger = logging.getLogger(__name__)

SOURCE_CHANGED = "scene_source_changed"
SLIDE_GONE = "hero_slide_unavailable"
NO_PHOTO = "hero_product_no_photo"


@dataclass(frozen=True, slots=True)
class StartResult:
    job: SceneJob
    created: bool


def _invalid(field: str, code: str) -> ValidationError:
    return ValidationError({field: [field_error("invalid", scenes.message_of(code))]})


def _active(slide_id: int, shape: str) -> SceneJob | None:
    return SceneJob.objects.filter(
        kind=enums.SceneJobKind.HERO,
        state__in=ACTIVE_SCENE_STATES,
        inputs__slide_id=slide_id,
        inputs__shape=shape,
    ).first()


def start(
    *,
    slide_id: int,
    shape: str,
    image_id: int | None,
    template_id: int | None,
    custom_prompt: str,
    actor: Any,
) -> StartResult:
    """Queue a picture of ``shape`` for the slide from one of its product's photos (``image_id``, or the main
    one), in a template's scene or a typed one; or return the one still being made (``created=False``)."""
    row = scenes.get_settings()
    if not row.enabled:
        raise scenes.ScenesDisabled()
    if not row.ai_enabled:
        raise scenes.AiScenesDisabled()
    slide = HeroSlide.objects.select_related("product").filter(pk=slide_id).first()
    if slide is None:
        raise ValidationError({"slide_id": [field_error("does_not_exist")]})
    if shape not in enums.HeroImageShape.values:
        raise ValidationError({"shape": [field_error("invalid_choice")]})
    custom = " ".join(custom_prompt.split())
    template: SceneTemplate | None = None
    if custom:
        if len(custom) > prompts.CUSTOM_MAX_CHARS:
            raise _invalid("custom_prompt", "scene_custom_text")
        snapshot = scenes._custom_snapshot(custom)
    else:
        template = SceneTemplate.objects.filter(pk=template_id, enabled=True).first() if template_id else None
        if template is None or template.kind != enums.SceneTemplateKind.AI_SCENE:
            raise _invalid("template_id", "scene_template_unavailable")
        snapshot = scenes._template_snapshot(template)
    photos = ProductImage.objects.filter(product_id=slide.product_id).order_by("position", "id")
    image = photos.filter(pk=image_id).first() if image_id is not None else photos.first()
    if image is None:
        raise _invalid("image_id", NO_PHOTO)
    draft = HeroSlideContent.objects.filter(slide=slide, stage=enums.HeroSlideStage.DRAFT).first()
    layout = draft.layout if draft is not None else enums.HeroLayout.EDITORIAL_LEFT.value
    active = _active(slide.pk, shape)
    if active is not None:
        return StartResult(job=active, created=False)
    if scenes.jobs_today(actor) >= row.per_user_daily_jobs:
        raise scenes.SceneDailyLimit()
    if scenes.spent_today() >= row.daily_budget_usd or scenes.spent_this_month() >= row.monthly_budget_usd:
        raise scenes.SceneBudgetExceeded()
    with transaction.atomic():
        job = SceneJob.objects.create(
            product=slide.product,
            source_sha256="",
            kind=enums.SceneJobKind.HERO,
            template=template,
            template_snapshot=snapshot,
            inputs={
                "slide_id": slide.pk,
                "shape": shape,
                "layout": layout,
                "image_id": image.pk,
                "sha256": image.sha256,
            },
            created_by=actor,
        )
        outbox.enqueue(topics.SCENE_QUEUED, {"job_id": job.pk}, dedupe_key=f"{topics.SCENE_QUEUED}:{job.pk}")
    logger.info("hero picture job %s queued (slide %s, %s)", job.pk, slide.pk, shape)
    return StartResult(job=job, created=True)


def run(job: SceneJob) -> SceneJob | None:
    """The worker side of a claimed hero picture job."""
    row = scenes.get_settings()
    usage = pipeline.Usage()
    inputs = dict(job.inputs or {})
    try:
        if not HeroSlide.objects.filter(pk=int(inputs.get("slide_id") or 0)).exists():
            return scenes.fail(job, SLIDE_GONE, usage=usage)
        image = ProductImage.objects.filter(pk=int(inputs.get("image_id") or 0)).first()
        if image is None or image.sha256 != inputs.get("sha256"):
            return scenes.fail(job, SOURCE_CHANGED, usage=usage)
        used = scenes.providers(row)
        config = scenes.config_of(row)
        snapshot = dict(job.template_snapshot or {})
        if snapshot.get("custom_text") and not snapshot.get("prompt"):
            snapshot["prompt"] = pipeline.custom_scene(str(snapshot["custom_text"]), used, config, usage)
            SceneJob.objects.filter(pk=job.pk).update(template_snapshot=snapshot)
        template = scenes.template_of(snapshot)
        photo = pipeline.load_photo(scenes._source_bytes(image))
        analysis = pipeline.analyse(photo, used, config, usage)
        cutout = banner.cutout_of(image.product_id, analysis, config)
        frame = hero.frame_of(str(inputs.get("shape")), str(inputs.get("layout")))
        result = hero.with_product(cutout, frame, template, used, config, usage)
    except pipeline.SceneError as exc:
        return scenes.fail(job, exc.code, usage=exc.usage or usage)
    except LLMError as exc:
        return scenes.fail(job, exc.code, usage=getattr(exc, "usage", None) or usage)
    except VaultError:
        return scenes.fail(job, "vault_unavailable", usage=usage)
    width, height = result.final.size
    candidate = ContentFile(compose.encode(result.final, "WEBP", 92), name=f"{job.pk}-hero.webp")
    box = result.product_boxes[0]
    with transaction.atomic():
        locked = SceneJob.objects.select_for_update().filter(pk=job.pk).first()
        if locked is None or locked.state != enums.JobState.RUNNING:
            return None
        locked.candidate.save(candidate.name or "hero.webp", candidate, save=False)
        locked.product_box = [
            round(box[0] / width, 5),
            round(box[1] / height, 5),
            round(box[2] / width, 5),
            round(box[3] / height, 5),
        ]
        locked.warnings = result.warnings
        locked.usage = scenes._usage_dict(usage)
        locked.cost_usd = scenes._cost(row, usage)
        locked.state = enums.JobState.SUCCEEDED
        instant = timeutils.now()
        locked.finished_at = instant
        locked.heartbeat_at = instant
        locked.expires_at = instant + timedelta(hours=row.candidate_ttl_hours)
        locked.save()
        return locked


def use_for_slide(job_id: int, *, actor: Any, request: Any = None) -> tuple[SceneJob, HeroSlide]:
    """The picture becomes the slide's draft picture of its shape (stored as an upload is). The website still
    shows the live copy until staff publish."""
    with transaction.atomic():
        job = scenes._reviewable(job_id)
        if job.kind != enums.SceneJobKind.HERO or not job.candidate:
            raise scenes.SceneNotReviewable()
        inputs = dict(job.inputs or {})
        slide = HeroSlide.objects.filter(pk=int(inputs.get("slide_id") or 0)).first()
        if slide is None:
            raise _invalid("slide_id", SLIDE_GONE)
        with job.candidate.storage.open(str(job.candidate.name), "rb") as handle:
            content = bytes(handle.read())
        saved = catalog_hero.set_picture(
            slide.pk, str(inputs.get("shape")), content, actor=actor, request=request, source="ai"
        )
        job.outcome = enums.SceneJobOutcome.ACCEPTED
        job.reviewed_at = timeutils.now()
        job.reviewed_by = actor
        job.save(update_fields=["outcome", "reviewed_at", "reviewed_by", "updated_at"])
        scenes._drop_files_on_commit(job)
        audit.record(
            action="assistant.hero_picture_used",
            entity_type="hero_slide",
            entity_id=str(slide.pk),
            actor=actor,
            request=request,
            after={"job_id": job.pk, "shape": inputs.get("shape"), "layout": inputs.get("layout")},
        )
    return job, saved


__all__ = [
    "NO_PHOTO",
    "SLIDE_GONE",
    "StartResult",
    "run",
    "start",
    "use_for_slide",
]
