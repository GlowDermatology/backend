"""The landing's hero slides (admin contract §2.22): what staff make and what the website shows of them.

A slide is for one product and has two copies of its content (:class:`HeroSlideContent`): the ``draft`` staff
edit and the ``live`` one the website shows. Every edit writes the draft; :func:`publish` copies it over the
live copy, so a change of a published slide is not public until it is published again, and
:func:`discard_changes` takes the draft back to what is live. The dates, the order and the product belong to
the slide itself and apply at once (they decide whether and where a slide shows, not what it says).

Pictures. A slide has a 5:4 picture and an optional 4:5 one for phones. Staff upload any photo with the crop
they chose (or none: the middle); it is checked like every upload, cut to the exact shape and stored as WebP
under ``hero/<slide>/<content hash>.webp``. The two copies of a slide may name the same file, so a file is
deleted only when neither names it (:func:`_release`), after the transaction commits.

Texts are plain strings rendered as HTML text by the website; ``layout``, ``tone`` and benefit icons come from
the enums. Nothing a person or a model typed reaches the page as markup or as a style.

Every write is audited and marks the website's landing stale (``storefront.HOME``, through the models).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from typing import Any

from django.core.files.base import ContentFile
from django.db import connection, transaction
from django.db.models import Prefetch, Q, QuerySet
from PIL import Image
from rest_framework.exceptions import NotFound, ValidationError

from glowderma.catalog.models import (
    HERO_BENEFITS_MAX,
    HERO_SLIDES_SHOWN,
    HeroSlide,
    HeroSlideContent,
    Product,
)
from glowderma.core import audit, enums, timeutils
from glowderma.core.api.exceptions import Conflict, field_error
from glowderma.core.images import ImageError, process_image
from glowderma.core.media import media_name
from glowderma.core.uzsource import N_

LANGUAGES = ("uz", "ru", "en")
TEXTS = ("headline", "subtitle", "badge")
LOOKS = ("layout", "tone", "overlay")
LOCK = "catalog_hero_slide_position"
DRAFT = enums.HeroSlideStage.DRAFT
LIVE = enums.HeroSlideStage.LIVE


@dataclass(frozen=True, slots=True)
class Shape:
    """A picture's shape: ``ratio`` = width / height; the stored size is at most ``width`` wide; a crop
    narrower than ``min_width`` px of the upload is too small to fill a hero."""

    ratio: float
    width: int
    min_width: int


SHAPES: dict[str, Shape] = {
    enums.HeroImageShape.DESKTOP.value: Shape(ratio=5 / 4, width=2000, min_width=1000),
    enums.HeroImageShape.MOBILE.value: Shape(ratio=4 / 5, width=1200, min_width=640),
}
FIELDS: dict[str, str] = {
    enums.HeroImageShape.DESKTOP.value: "image",
    enums.HeroImageShape.MOBILE.value: "image_mobile",
}
RATIO_TOLERANCE = 0.02
CROP_SLACK = 0.002
QUALITY = 90

INVALID_CROP = N_("Kesish chegarasi rasm ichida va kerakli shaklda bo‘lishi kerak.")
TOO_SMALL: dict[str, str] = {
    enums.HeroImageShape.DESKTOP.value: N_(
        "Rasm juda kichik: tanlangan qism kamida 1000 piksel enida bo‘lsin."
    ),
    enums.HeroImageShape.MOBILE.value: N_(
        "Rasm juda kichik: tanlangan qism kamida 640 piksel enida bo‘lsin."
    ),
}
IMAGE_NEEDED = N_("E’lon qilish uchun 5:4 rasm kerak.")
HEADLINE_NEEDED = N_("E’lon qilish uchun sarlavha (o‘zbekcha) kerak.")


class HeroSlideArchived(Conflict):
    default_code = "hero_slide_archived"
    default_detail = N_("Slayd arxivda: avval uni qaytaring.")


class HeroSlideNotPublished(Conflict):
    default_code = "hero_slide_not_published"
    default_detail = N_("Slayd e’lon qilinmagan.")


class HeroSlidePublished(Conflict):
    default_code = "hero_slide_published"
    default_detail = N_("E’lon qilingan slayd o‘chirilmaydi: avval uni saytdan oling.")


@dataclass(slots=True)
class SlideInput:
    """Validated body of ``PATCH hero-slides/{id}/`` (unset keys stay ``None``; a date is set when its
    ``_set`` flag is, so ``null`` clears it). Text leaves are merged; ``benefits`` replaces the list."""

    product: Product | None = None
    starts_at: Any = None
    starts_at_set: bool = False
    ends_at: Any = None
    ends_at_set: bool = False
    headline: dict[str, str] | None = None
    subtitle: dict[str, str] | None = None
    badge: dict[str, str] | None = None
    benefits: list[dict[str, str]] | None = None
    layout: str | None = None
    tone: str | None = None
    overlay: int | None = None


# --- reads --------------------------------------------------------------------------------------------------


def slide_queryset() -> QuerySet[HeroSlide]:
    """Slides with their product and both copies of their content (``contents_list``)."""
    return HeroSlide.objects.select_related("product", "created_by", "updated_by").prefetch_related(
        Prefetch("contents", queryset=HeroSlideContent.objects.order_by("stage"), to_attr="contents_list")
    )


def content_of(slide: HeroSlide, stage: str) -> HeroSlideContent | None:
    rows = getattr(slide, "contents_list", None)
    if rows is None:
        rows = list(slide.contents.all())
    return next((row for row in rows if row.stage == stage), None)


def content_values(content: HeroSlideContent) -> dict[str, Any]:
    """Everything a copy says and shows, as plain values: what publishing copies and what audits keep."""
    values: dict[str, Any] = {
        "image": content.image.name or "",
        "image_width": content.image_width,
        "image_height": content.image_height,
        "image_mobile": content.image_mobile.name or "",
        "image_mobile_width": content.image_mobile_width,
        "image_mobile_height": content.image_mobile_height,
        "benefits": list(content.benefits or []),
    }
    for text in TEXTS:
        for language in LANGUAGES:
            values[f"{text}_{language}"] = getattr(content, f"{text}_{language}")
    for look in LOOKS:
        values[look] = getattr(content, look)
    return values


def has_changes(slide: HeroSlide) -> bool:
    """Whether the draft differs from what the website shows (always false for a slide never published)."""
    draft, live = content_of(slide, DRAFT), content_of(slide, LIVE)
    return draft is not None and live is not None and content_values(draft) != content_values(live)


def shown_now(now: datetime | None = None) -> list[tuple[HeroSlide, HeroSlideContent]]:
    """The published slides inside their dates with their live copy, in order (the website shows those whose
    product customers can see; ``customers`` checks that with its product cards). One query and a prefetch."""
    instant = timeutils.now() if now is None else now
    slides = (
        slide_queryset()
        .filter(status=enums.HeroSlideStatus.PUBLISHED)
        .filter(Q(starts_at__isnull=True) | Q(starts_at__lte=instant))
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=instant))
        .order_by("position", "id")
    )
    shown = []
    for slide in slides:
        live = content_of(slide, LIVE)
        if live is not None:
            shown.append((slide, live))
    return shown


# --- pictures -----------------------------------------------------------------------------------------------


def _crop_box(crop: Sequence[float] | None, size: tuple[int, int], shape: str) -> tuple[int, int, int, int]:
    """The pixels to keep: staff's crop ``[x, y, width, height]`` (shares of the photo) or, without one, the
    largest piece of the shape from the middle."""
    width, height = size
    spec = SHAPES[shape]
    if crop is None:
        crop_w = min(float(width), height * spec.ratio)
        crop_h = crop_w / spec.ratio
        left, top = (width - crop_w) / 2, (height - crop_h) / 2
    else:
        if len(crop) != 4 or not all(isinstance(value, int | float) for value in crop):
            raise ValidationError({"crop": [field_error("invalid_crop", INVALID_CROP)]})
        x, y, w, h = (float(value) for value in crop)
        inside = w > 0 and h > 0 and x >= -CROP_SLACK and y >= -CROP_SLACK
        if not inside or x + w > 1 + CROP_SLACK or y + h > 1 + CROP_SLACK:
            raise ValidationError({"crop": [field_error("invalid_crop", INVALID_CROP)]})
        left, top, crop_w, crop_h = x * width, y * height, w * width, h * height
        if abs(crop_w / crop_h - spec.ratio) > RATIO_TOLERANCE * spec.ratio:
            raise ValidationError({"crop": [field_error("invalid_crop", INVALID_CROP)]})
    if crop_w < spec.min_width - 0.5:
        raise ValidationError({"image": [field_error("crop_too_small", TOO_SMALL[shape])]})
    left_px = max(0, min(round(left), width - 1))
    top_px = max(0, min(round(top), height - 1))
    return left_px, top_px, min(width, left_px + round(crop_w)), min(height, top_px + round(crop_h))


def render_picture(uploaded: Any, shape: str, crop: Sequence[float] | None = None) -> tuple[bytes, int, int]:
    """An upload as a slide's picture: checked like every image, cut to the exact shape, WebP.
    Returns ``(content, width, height)``."""
    try:
        processed = process_image(uploaded)
    except ImageError as exc:
        raise ValidationError({"image": [field_error(exc.code)]}) from exc
    spec = SHAPES[shape]
    with Image.open(BytesIO(processed.content)) as source:
        source.load()
        image = source.convert("RGB")
    piece = image.crop(_crop_box(crop, image.size, shape))
    width = min(piece.width, spec.width)
    height = round(width / spec.ratio)
    piece = piece.resize((width, height), Image.Resampling.LANCZOS)
    output = BytesIO()
    piece.save(output, format="WEBP", quality=QUALITY, method=5)
    return output.getvalue(), width, height


def _names(slide_id: int) -> set[str]:
    """Every stored picture the slide's copies name now."""
    names: set[str] = set()
    for image, mobile in HeroSlideContent.objects.filter(slide_id=slide_id).values_list(
        "image", "image_mobile"
    ):
        names.update(name for name in (image, mobile) if name)
    return names


def _release(slide_id: int, before: set[str], storage: Any) -> None:
    """Deletes, once the transaction commits, the pictures in ``before`` that no copy names any more."""
    gone = before - _names(slide_id)
    if gone:
        transaction.on_commit(lambda: [storage.delete(name) for name in sorted(gone)])


def _storage() -> Any:
    return HeroSlideContent._meta.get_field("image").storage


# --- writes -------------------------------------------------------------------------------------------------


def _advisory_lock() -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [LOCK])


def _locked(slide_id: int) -> HeroSlide:
    slide = HeroSlide.objects.select_for_update().filter(pk=slide_id).first()
    if slide is None:
        raise NotFound
    return slide


def _draft(slide: HeroSlide) -> HeroSlideContent:
    draft = HeroSlideContent.objects.select_for_update().filter(slide=slide, stage=DRAFT).first()
    if draft is None:  # every slide is created with one
        draft = HeroSlideContent.objects.create(slide=slide, stage=DRAFT)
    return draft


def _snapshot(slide: HeroSlide) -> dict[str, Any]:
    draft = HeroSlideContent.objects.filter(slide=slide, stage=DRAFT).first()
    return {
        "product_id": slide.product_id,
        "status": slide.status,
        "position": slide.position,
        "starts_at": slide.starts_at,
        "ends_at": slide.ends_at,
        **({f"draft.{key}": value for key, value in content_values(draft).items()} if draft else {}),
    }


def _diff(before: dict[str, Any], after: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    changed = [key for key in after if before.get(key) != after[key]]
    return {key: before.get(key) for key in changed}, {key: after[key] for key in changed}


def _touch(slide: HeroSlide, actor: Any) -> None:
    slide.updated_by = actor
    slide.save()


def _record(action: str, slide: HeroSlide, actor: Any, request: Any, **values: Any) -> None:
    audit.record(
        action=action,
        entity_type="hero_slide",
        entity_id=str(slide.pk),
        actor=actor,
        request=request,
        **values,
    )


def reload(slide_id: int) -> HeroSlide:
    return slide_queryset().get(pk=slide_id)


def create_slide(
    product: Product, *, layout: str | None = None, tone: str | None = None, actor: Any, request: Any = None
) -> HeroSlide:
    """A draft slide for ``product``, last in the order, with an empty draft copy in the given looks."""
    with transaction.atomic():
        _advisory_lock()
        last = HeroSlide.objects.order_by("-position").values_list("position", flat=True).first()
        slide = HeroSlide.objects.create(
            product=product,
            position=0 if last is None else int(last) + 1,
            created_by=actor,
            updated_by=actor,
        )
        looks = {key: value for key, value in (("layout", layout), ("tone", tone)) if value}
        HeroSlideContent.objects.create(slide=slide, stage=DRAFT, **looks)
        _record("hero_slide.created", slide, actor, request, after=_snapshot(slide))
    return reload(slide.pk)


def _clean_benefits(benefits: list[dict[str, str]]) -> list[dict[str, str]]:
    """Benefits as stored: the icon and the three texts; one with no Uzbek text is dropped."""
    cleaned = []
    for benefit in benefits[:HERO_BENEFITS_MAX]:
        texts = {language: " ".join(str(benefit.get(language) or "").split()) for language in LANGUAGES}
        if texts["uz"]:
            cleaned.append({"icon": str(benefit["icon"]), **texts})
    return cleaned


def update_slide(slide_id: int, data: SlideInput, *, actor: Any, request: Any = None) -> HeroSlide:
    """Writes the draft copy (texts, benefits, looks) and the slide's own product and dates."""
    with transaction.atomic():
        slide = _locked(slide_id)
        draft = _draft(slide)
        before = _snapshot(slide)
        if data.product is not None:
            slide.product = data.product
        if data.starts_at_set:
            slide.starts_at = data.starts_at
        if data.ends_at_set:
            slide.ends_at = data.ends_at
        if slide.starts_at is not None and slide.ends_at is not None and slide.ends_at <= slide.starts_at:
            raise ValidationError({"ends_at": [field_error("invalid")]})
        for text in TEXTS:
            leaves = getattr(data, text)
            for language, value in (leaves or {}).items():
                if language in LANGUAGES:
                    setattr(draft, f"{text}_{language}", " ".join(str(value).split()))
        if data.benefits is not None:
            draft.benefits = _clean_benefits(data.benefits)
        for look in LOOKS:
            value = getattr(data, look)
            if value is not None:
                setattr(draft, look, value)
        draft.save()
        _touch(slide, actor)
        diff_before, diff_after = _diff(before, _snapshot(slide))
        if diff_after:
            _record("hero_slide.updated", slide, actor, request, before=diff_before, after=diff_after)
    return reload(slide_id)


def set_picture(
    slide_id: int,
    shape: str,
    uploaded: Any,
    *,
    crop: Sequence[float] | None = None,
    actor: Any,
    request: Any = None,
    source: str = "upload",
) -> HeroSlide:
    """Stores ``uploaded`` as the draft copy's picture of ``shape`` (the previous file goes once nothing names
    it). ``source`` is ``upload`` or ``ai`` (a generated picture staff accepted), for the audit."""
    content, width, height = render_picture(uploaded, shape, crop)
    field = FIELDS[shape]
    with transaction.atomic():
        slide = _locked(slide_id)
        draft = _draft(slide)
        before = _names(slide.pk)
        previous = getattr(draft, field).name or ""
        name = media_name("hero", slide.pk, content, "webp").rsplit("/", 1)[-1]
        target = f"hero/{slide.pk}/{name}"
        storage = _storage()
        if not storage.exists(target):  # the same picture again (or the live copy's) is one file
            storage.save(target, ContentFile(content))
        setattr(draft, field, target)
        setattr(draft, f"{field}_width", width)
        setattr(draft, f"{field}_height", height)
        draft.save()
        _touch(slide, actor)
        _release(slide.pk, before, storage)
        _record(
            "hero_slide.picture_set",
            slide,
            actor,
            request,
            before={field: previous},
            after={field: target, "width": width, "height": height, "source": source},
        )
    return reload(slide_id)


def remove_picture(slide_id: int, shape: str, *, actor: Any, request: Any = None) -> HeroSlide:
    field = FIELDS[shape]
    with transaction.atomic():
        slide = _locked(slide_id)
        draft = _draft(slide)
        before = _names(slide.pk)
        previous = getattr(draft, field).name or ""
        if previous:
            setattr(draft, field, "")
            setattr(draft, f"{field}_width", None)
            setattr(draft, f"{field}_height", None)
            draft.save()
            _touch(slide, actor)
            _release(slide.pk, before, _storage())
            _record(
                "hero_slide.picture_removed",
                slide,
                actor,
                request,
                before={field: previous},
                after={field: ""},
            )
    return reload(slide_id)


def publish(slide_id: int, *, actor: Any, request: Any = None) -> HeroSlide:
    """The draft becomes what the website shows. It needs the 5:4 picture and the Uzbek headline (the other
    languages fall back to it); an archived slide is restored first."""
    with transaction.atomic():
        slide = _locked(slide_id)
        if slide.status == enums.HeroSlideStatus.ARCHIVED:
            raise HeroSlideArchived()
        draft = _draft(slide)
        errors: dict[str, Any] = {}
        if not draft.image:
            errors["image"] = [field_error("required", IMAGE_NEEDED)]
        if not draft.headline_uz:
            errors["headline"] = {"uz": [field_error("required", HEADLINE_NEEDED)]}
        if errors:
            raise ValidationError(errors)
        before = _names(slide.pk)
        was = slide.status
        values = content_values(draft)
        HeroSlideContent.objects.update_or_create(slide=slide, stage=LIVE, defaults=values)
        slide.status = enums.HeroSlideStatus.PUBLISHED
        slide.published_at = timeutils.now()
        _touch(slide, actor)
        _release(slide.pk, before, _storage())
        _record(
            "hero_slide.published",
            slide,
            actor,
            request,
            before={"status": was},
            after={"status": slide.status, **{f"live.{key}": value for key, value in values.items()}},
        )
    return reload(slide_id)


def _withdraw(slide: HeroSlide, status: str) -> None:
    """Takes the slide off the website: no live copy, the draft keeps everything."""
    before = _names(slide.pk)
    HeroSlideContent.objects.filter(slide=slide, stage=LIVE).delete()
    slide.status = status
    _release(slide.pk, before, _storage())


def unpublish(slide_id: int, *, actor: Any, request: Any = None) -> HeroSlide:
    with transaction.atomic():
        slide = _locked(slide_id)
        if slide.status != enums.HeroSlideStatus.PUBLISHED:
            raise HeroSlideNotPublished()
        _withdraw(slide, enums.HeroSlideStatus.DRAFT)
        _touch(slide, actor)
        _record(
            "hero_slide.unpublished",
            slide,
            actor,
            request,
            before={"status": enums.HeroSlideStatus.PUBLISHED},
            after={"status": slide.status},
        )
    return reload(slide_id)


def discard_changes(slide_id: int, *, actor: Any, request: Any = None) -> HeroSlide:
    """The draft goes back to what the website shows."""
    with transaction.atomic():
        slide = _locked(slide_id)
        live = HeroSlideContent.objects.filter(slide=slide, stage=LIVE).first()
        if slide.status != enums.HeroSlideStatus.PUBLISHED or live is None:
            raise HeroSlideNotPublished()
        before = _names(slide.pk)
        HeroSlideContent.objects.filter(slide=slide, stage=DRAFT).update(
            **content_values(live), updated_at=timeutils.now()
        )
        _touch(slide, actor)
        _release(slide.pk, before, _storage())
        _record("hero_slide.changes_discarded", slide, actor, request)
    return reload(slide_id)


def archive(slide_id: int, *, actor: Any, request: Any = None) -> HeroSlide:
    """Off the website and out of the working list; its draft is kept and it can be restored."""
    with transaction.atomic():
        slide = _locked(slide_id)
        was = slide.status
        if was != enums.HeroSlideStatus.ARCHIVED:
            _withdraw(slide, enums.HeroSlideStatus.ARCHIVED)
            _touch(slide, actor)
            _record(
                "hero_slide.archived",
                slide,
                actor,
                request,
                before={"status": was},
                after={"status": slide.status},
            )
    return reload(slide_id)


def restore(slide_id: int, *, actor: Any, request: Any = None) -> HeroSlide:
    """An archived slide is a draft again, last in the order."""
    with transaction.atomic():
        _advisory_lock()
        slide = _locked(slide_id)
        if slide.status == enums.HeroSlideStatus.ARCHIVED:
            last = (
                HeroSlide.objects.exclude(status=enums.HeroSlideStatus.ARCHIVED)
                .order_by("-position")
                .values_list("position", flat=True)
                .first()
            )
            slide.status = enums.HeroSlideStatus.DRAFT
            slide.position = 0 if last is None else int(last) + 1
            _touch(slide, actor)
            _record(
                "hero_slide.restored",
                slide,
                actor,
                request,
                before={"status": enums.HeroSlideStatus.ARCHIVED},
                after={"status": slide.status},
            )
    return reload(slide_id)


def delete_slide(slide_id: int, *, actor: Any, request: Any = None) -> None:
    """Removes a draft or archived slide with its pictures (a published one is taken off the site first)."""
    with transaction.atomic():
        slide = _locked(slide_id)
        if slide.status == enums.HeroSlideStatus.PUBLISHED:
            raise HeroSlidePublished()
        snapshot = _snapshot(slide)
        names = _names(slide.pk)
        storage = _storage()
        slide.delete()
        if names:
            transaction.on_commit(lambda: [storage.delete(name) for name in sorted(names)])
        audit.record(
            action="hero_slide.deleted",
            entity_type="hero_slide",
            entity_id=str(slide_id),
            actor=actor,
            request=request,
            before=snapshot,
        )


def reorder(ids: Sequence[int], *, actor: Any, request: Any = None) -> list[HeroSlide]:
    """The order of the working list (every slide that is not archived), as the carousel shows it."""
    with transaction.atomic():
        _advisory_lock()
        working = HeroSlide.objects.exclude(status=enums.HeroSlideStatus.ARCHIVED)
        current = list(working.order_by("position", "id").values_list("id", flat=True))
        if sorted(ids) != sorted(current) or len(set(ids)) != len(ids):
            raise ValidationError({"ids": [field_error("mismatch")]})
        for position, slide_id in enumerate(ids):
            slide = HeroSlide.objects.get(pk=slide_id)
            if slide.position != position:
                slide.position = position
                slide.save(update_fields=["position", "updated_at"])
        audit.record(
            action="hero_slide.reordered",
            entity_type="hero_slide",
            entity_id="",
            actor=actor,
            request=request,
            before={"ids": current},
            after={"ids": list(ids)},
        )
    return list(slide_queryset().exclude(status=enums.HeroSlideStatus.ARCHIVED).order_by("position", "id"))


__all__ = [
    "FIELDS",
    "HERO_SLIDES_SHOWN",
    "LANGUAGES",
    "SHAPES",
    "TEXTS",
    "HeroSlideArchived",
    "HeroSlideNotPublished",
    "HeroSlidePublished",
    "SlideInput",
    "archive",
    "content_of",
    "content_values",
    "create_slide",
    "delete_slide",
    "discard_changes",
    "has_changes",
    "publish",
    "reload",
    "remove_picture",
    "render_picture",
    "reorder",
    "restore",
    "set_picture",
    "shown_now",
    "slide_queryset",
    "unpublish",
    "update_slide",
]
