"""OpenAPI declarations for the admin hero slides (admin contract §2.22)."""

from __future__ import annotations

from drf_spectacular.utils import OpenApiParameter, extend_schema

from glowderma.core import enums
from glowderma.core.api.schema import ADMIN_ERRORS, OPTIONAL_IDEMPOTENCY_KEY_HEADER
from glowderma.customers.api.admin.serializers import (
    HeroPictureSerializer,
    HeroSlideCreateSerializer,
    HeroSlideOrderSerializer,
    HeroSlidePatchSerializer,
    HeroSlideSerializer,
    HeroSlidesSerializer,
)

HERO_ACTIONS = ("publish", "unpublish", "discard", "archive", "restore")
ACTION = OpenApiParameter("action", str, OpenApiParameter.PATH, enum=HERO_ACTIONS)
SHAPE = OpenApiParameter(
    "shape", str, OpenApiParameter.QUERY, enum=enums.HeroImageShape.values, required=True
)
ARCHIVED = OpenApiParameter(
    "archived", bool, OpenApiParameter.QUERY, description="true = the archive instead of the working list."
)

HERO_SLIDES_GET = extend_schema(
    operation_id="admin_hero_slides_list",
    description=(
        "The landing's hero slides: the working list (drafts and published ones) in the carousel's order, "
        "or the archive. Each has the copy staff edit (`draft`), the copy the website shows (`live`), "
        "`has_changes`, and whether it is on the landing now (`showing`, else `issue`)."
    ),
    parameters=[ARCHIVED],
    responses={200: HeroSlidesSerializer, **ADMIN_ERRORS},
)

HERO_SLIDES_POST = extend_schema(
    operation_id="admin_hero_slides_create",
    description="A draft slide for a product, last in the order (several slides may show one product).",
    parameters=[OPTIONAL_IDEMPOTENCY_KEY_HEADER],
    request=HeroSlideCreateSerializer,
    responses={201: HeroSlideSerializer, **ADMIN_ERRORS},
)

HERO_SLIDE_GET = extend_schema(
    operation_id="admin_hero_slides_retrieve", responses={200: HeroSlideSerializer, **ADMIN_ERRORS}
)

HERO_SLIDE_PATCH = extend_schema(
    operation_id="admin_hero_slides_partial_update",
    description=(
        "Edits the draft copy (`headline`, `subtitle`, `badge`: leaves merged; `benefits`: the list "
        "replaced, at most 3; `layout`, `tone`, `overlay`) and the slide's own `product_id`, `starts_at` "
        "and `ends_at` (these apply at once). A published slide keeps showing its live copy until "
        "`publish`. 400 `ends_at` `invalid` when it is not after `starts_at`."
    ),
    parameters=[OPTIONAL_IDEMPOTENCY_KEY_HEADER],
    request=HeroSlidePatchSerializer,
    responses={200: HeroSlideSerializer, **ADMIN_ERRORS},
)

HERO_SLIDE_DELETE = extend_schema(
    operation_id="admin_hero_slides_destroy",
    description="Deletes a draft or archived slide with its pictures. 409 `hero_slide_published`.",
    parameters=[OPTIONAL_IDEMPOTENCY_KEY_HEADER],
    responses={204: None, **ADMIN_ERRORS},
)

HERO_SLIDE_ACTION_POST = extend_schema(
    operation_id="admin_hero_slides_action_create",
    description=(
        "`publish`: the draft becomes what the website shows (400 `image` / `headline.uz` `required` "
        "without the 5:4 picture or the Uzbek headline; 409 `hero_slide_archived`). `unpublish`: off the "
        "website, the draft kept (409 `hero_slide_not_published`). `discard`: the draft goes back to the "
        "live copy (409 `hero_slide_not_published`). `archive`: off the website and out of the working "
        "list. `restore`: an archived slide is a draft again, last in the order."
    ),
    parameters=[ACTION, OPTIONAL_IDEMPOTENCY_KEY_HEADER],
    request=None,
    responses={200: HeroSlideSerializer, **ADMIN_ERRORS},
)

HERO_SLIDE_PICTURE_PUT = extend_schema(
    operation_id="admin_hero_slides_picture_update",
    description=(
        "The draft's picture of a `shape` (multipart: the file part `image`, `shape`, optional `crop`): "
        "`desktop` is 5:4 (stored up to 2000 px wide), `mobile` 4:5 (up to 1200 px). The upload is checked "
        "like every image (JPEG, PNG or WebP up to 5 MB), cut to the exact shape (`crop`, or its middle) "
        "and stored as WebP. 400 `image` `crop_too_small` when the kept part is under 1000 px (desktop) or "
        "640 px (mobile) wide, `crop` `invalid_crop` for a crop outside the photo or of another shape."
    ),
    parameters=[OPTIONAL_IDEMPOTENCY_KEY_HEADER],
    request={"multipart/form-data": HeroPictureSerializer},
    responses={200: HeroSlideSerializer, **ADMIN_ERRORS},
)

HERO_SLIDE_PICTURE_DELETE = extend_schema(
    operation_id="admin_hero_slides_picture_destroy",
    description="Removes the draft's picture of a `shape` (the live copy keeps its own until `publish`).",
    parameters=[SHAPE, OPTIONAL_IDEMPOTENCY_KEY_HEADER],
    responses={200: HeroSlideSerializer, **ADMIN_ERRORS},
)

HERO_SLIDES_ORDER_PUT = extend_schema(
    operation_id="admin_hero_slides_order_update",
    description="The order of the working list: every slide that is not archived, each once (`mismatch`).",
    parameters=[OPTIONAL_IDEMPOTENCY_KEY_HEADER],
    request=HeroSlideOrderSerializer,
    responses={200: HeroSlidesSerializer, **ADMIN_ERRORS},
)

__all__ = [
    "HERO_ACTIONS",
    "HERO_SLIDES_GET",
    "HERO_SLIDES_ORDER_PUT",
    "HERO_SLIDES_POST",
    "HERO_SLIDE_ACTION_POST",
    "HERO_SLIDE_DELETE",
    "HERO_SLIDE_GET",
    "HERO_SLIDE_PATCH",
    "HERO_SLIDE_PICTURE_DELETE",
    "HERO_SLIDE_PICTURE_PUT",
]
