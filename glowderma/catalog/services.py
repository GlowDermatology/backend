"""Transactional writes of `catalog` (contract §2.3–§2.5; design 01 §4).

Every function runs in its own transaction, takes the row locks the design names (the product row for
image writes, an advisory lock for category / banner positions) and writes the audit row in the same
transaction. Views validate shapes with serializers and call these with validated data; the two business
rules that need the resulting state — the product **active rule** and the exact-set reorders — live here.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Any, Literal

from django.core.files.base import ContentFile
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from rest_framework.exceptions import NotFound, ValidationError

from glowderma.catalog import selectors
from glowderma.catalog import storefront as catalog_storefront
from glowderma.catalog.models import (
    HOME_PICK_LIMITS,
    PRODUCT_SLUG_CONSTRAINT,
    Banner,
    Brand,
    Category,
    HomePick,
    Product,
    ProductAttribute,
    ProductImage,
    ProductStock,
    SkinConcern,
    SkinType,
)
from glowderma.core import audit, enums, integration_modes, renditions, storefront, timeutils
from glowderma.core.api.exceptions import Conflict, field_error
from glowderma.core.images import ImageError, ProcessedImage, process_image
from glowderma.core.media import media_name
from glowderma.core.uzsource import N_
from glowderma.core.variants import delete_with_variants, store_variants
from glowderma.integrations.billz.ports import BillzListingIncomplete, BillzProduct

logger = logging.getLogger(__name__)

MAX_PRODUCT_IMAGES = 8
MIN_PRICE = 1_000
TEXT_FIELDS = ("name", "short_description", "description", "ingredients", "usage")
LANGUAGES = ("uz", "ru", "en")
# Admin contract §2.3 length limits (characters) of the editable texts; the serializers and the AI assistant's
# validation read them from here.
TEXT_MAX_LENGTHS = {
    "name": 120,
    "short_description": 300,
    "description": 2000,
    "ingredients": 1000,
    "usage": 1000,
}
SEO_MAX_LENGTHS = {"title": 120, "description": 300}
ALT_MAX_LENGTH = 160
PRODUCT_CHANGED = N_("Mahsulot boshqa joyda o‘zgartirildi: sahifani yangilab, qayta urinib ko‘ring.")
PRODUCT_CHANGED_CODE = "product_changed"
CROP_MESSAGES = {
    "invalid_crop": N_("Kesish chegarasi rasm ichida va kerakli shaklda bo‘lishi kerak."),
    "crop_too_small": N_("Kesilgan qism juda kichik: kamida 200 piksel bo‘lsin."),
}
LAST_IMAGE_OF_ACTIVE = N_("Faol mahsulotda kamida bitta rasm bo‘lsin.")
CATEGORY_HAS_PRODUCTS = N_("Kategoriyada mahsulotlar bor.")
BRAND_IN_USE = N_("Brendda mahsulotlar bor.")
BRAND_IN_USE_CODE = "brand_in_use"
CATEGORY_LOCK = "catalog_category_position"
BANNER_LOCK = "catalog_banner_position"
BILLZ_ID_TAKEN = N_("Bu Billz ID bilan mahsulot allaqachon bor.")
PRODUCT_SLUG_TAKEN = N_("Bu manzil (slug) boshqa mahsulotda bor.")
SEO_FIELDS = ("title", "description")
# Admin contract §2.3/§2.14, customer contract §2.3/§6.14: a fake Billz under the production settings never
# invents or refreshes Billz fields or stock.
BILLZ_FAKE_MODE = N_(
    "Billz sinov rejimida: Billz ma’lumotlarini olib bo‘lmaydi. Billz ulanganidan keyin qayta urinib ko‘ring."
)
BILLZ_FAKE_MODE_CODE = "billz_fake_mode"
# PostgreSQL names of the two ``unique=True`` columns (``<table>_<column>_key``, see the 0001 migration).
PRODUCT_BILLZ_ID_CONSTRAINT = "catalog_product_billz_id_key"
CATEGORY_SLUG_CONSTRAINT = "catalog_category_slug_key"

type UpsertOutcome = Literal["created", "updated", "unchanged"]


def _advisory_lock(key: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [key])


def _basename(name: str) -> str:
    return PurePosixPath(name).name


def _delete_file_on_commit(field: Any) -> None:
    """Remove the stored file and its variants once the transaction commits."""
    _delete_name_on_commit(field.storage, field.name or "")


def _delete_name_on_commit(storage: Any, name: str) -> None:
    if name:
        transaction.on_commit(lambda: delete_with_variants(storage, name))


def _delete_renditions_on_commit(storage: Any, current: Any) -> None:
    if isinstance(current, dict) and current:
        snapshot = dict(current)
        transaction.on_commit(lambda: renditions.delete(storage, snapshot))


def _diff(before: dict[str, Any], after: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    changed = [key for key in after if before.get(key) != after[key]]
    return {key: before.get(key) for key in changed}, {key: after[key] for key in changed}


def _violates(exc: IntegrityError, constraint: str) -> bool:
    """Whether ``exc`` is the unique violation of ``constraint`` (psycopg ``diag``, else the message text)."""
    cause = exc.__cause__
    name = getattr(getattr(cause, "diag", None), "constraint_name", None)
    if name is not None:
        return bool(name == constraint)
    return constraint in str(exc)  # pragma: no cover - a driver without diagnostics


def _save_unique(save: Any, constraint: str, field: str, message: str | None = None) -> None:
    """Run ``save`` in a savepoint; a unique violation of ``constraint`` becomes 400 ``unique`` on ``field``.

    The serializers pre-check uniqueness for the ordinary case; this covers the race (two staff, or an admin
    create against the Billz import) where both pass the check and the loser would otherwise be a 500.
    """
    try:
        with transaction.atomic():
            save()
    except IntegrityError as exc:
        if not _violates(exc, constraint):
            raise
        raise ValidationError({field: [field_error("unique", message)]}) from exc


def _save_product(product: Product) -> None:
    def save() -> None:
        # a slug another request took meanwhile is the slug field's unique error, not a 500
        _save_unique(product.save, PRODUCT_SLUG_CONSTRAINT, "slug", PRODUCT_SLUG_TAKEN)

    _save_unique(save, PRODUCT_BILLZ_ID_CONSTRAINT, "billz_id", BILLZ_ID_TAKEN)


def _process(uploaded: Any, field: str) -> ProcessedImage:
    try:
        return process_image(uploaded)
    except ImageError as exc:
        raise ValidationError({field: [field_error(exc.code)]}) from exc


# --- products -----------------------------------------------------------------------------------------------


@dataclass(slots=True)
class ProductInput:
    """Validated body of ``POST products/`` / ``PATCH products/{id}/`` (unset keys stay ``None``)."""

    billz_id: str | None = None
    billz_product: BillzProduct | None = None  # fetched by the serializer when billz_id is set / changed
    texts: dict[str, dict[str, str]] | None = None  # language-first, leaves only
    price: int | None = None
    category: Category | None = None
    category_set: bool = False  # distinguishes "category": null from an absent key
    promo: bool | None = None
    status: str | None = None
    slug: str | None = None  # B-W1: an edited website URL segment (None = keep / derive on create)
    brand: Brand | None = None  # B2: a staff-owned attribute (Billz never writes it)
    brand_set: bool = False  # distinguishes "brand_id": null from an absent key
    skin_types: Sequence[SkinType] | None = None  # None = keep; a list (even empty) replaces the set
    concerns: Sequence[SkinConcern] | None = None
    seo: dict[str, dict[str, str]] | None = None  # B-W1: language-first {title, description}, leaf merge
    # image id → {language: alt} leaves (the AI assistant's apply; the API edits alt via the image PATCH)
    image_alt: dict[int, dict[str, str]] | None = None
    # snapshot key (``product_snapshot``) → the value the caller last saw; checked under the row lock, any
    # difference is 409 ``product_changed`` and nothing is written (the AI assistant's apply)
    expected: dict[str, Any] | None = None


class ProductChanged(Conflict):
    """409 ``product_changed``: a key of ``ProductInput.expected`` no longer has the expected value.

    ``keys`` lists the differing snapshot keys (for in-process callers; the response carries only the
    envelope)."""

    default_code = PRODUCT_CHANGED_CODE
    default_detail = PRODUCT_CHANGED

    def __init__(self, keys: Sequence[str]) -> None:
        super().__init__(PRODUCT_CHANGED, code=PRODUCT_CHANGED_CODE)
        self.keys = list(keys)


def _apply_seo(obj: Any, seo: dict[str, dict[str, str]] | None) -> None:
    """Merge ``seo`` (B-W1, language-first ``{title, description}`` leaves) into ``seo_<leaf>_<language>``."""
    for language, leaves in (seo or {}).items():
        for leaf, value in leaves.items():
            setattr(obj, f"seo_{leaf}_{language}", value.strip())


def _seo_snapshot(obj: Any) -> dict[str, Any]:
    return {
        f"seo.{language}.{leaf}": getattr(obj, f"seo_{leaf}_{language}")
        for language in LANGUAGES
        for leaf in SEO_FIELDS
    }


def product_snapshot(product: Product, images: Iterable[ProductImage] | None = None) -> dict[str, Any]:
    """The admin-owned fields as flat dotted keys (the audit diff of ``product.updated``); the image alt texts
    are ``images.{id}.alt.{language}`` (``images`` = the loaded rows, else read)."""
    snapshot: dict[str, Any] = {
        "billz_id": product.billz_id,
        "price": product.price,
        "category": product.category.slug if product.category_id and product.category else None,
        "promo": product.promo,
        "status": product.status,
    }
    for language in LANGUAGES:
        for field in TEXT_FIELDS:
            snapshot[f"texts.{language}.{field}"] = getattr(product, f"{field}_{language}")
    snapshot["slug"] = product.slug
    snapshot.update(_seo_snapshot(product))
    if images is None:
        images = product.images.all() if product.pk is not None else ()
    for image in images:
        snapshot.update(_image_alt_snapshot(image))
    return snapshot


def _attribute_snapshot(product: Product) -> dict[str, Any]:
    """The B2 attributes as audit keys (slugs). Kept out of ``product_snapshot``: that one also feeds the AI
    assistant's ``expected`` check and prompt."""
    return {
        "brand": product.brand.slug if product.brand_id and product.brand else None,
        "skin_types": sorted(product.skin_types.values_list("slug", flat=True)),
        "concerns": sorted(product.concerns.values_list("slug", flat=True)),
    }


def _apply_attribute_sets(product: Product, data: ProductInput) -> None:
    """Replace the skin types / concerns the input carries (after the row is saved)."""
    if data.skin_types is not None:
        product.skin_types.set(data.skin_types)
    if data.concerns is not None:
        product.concerns.set(data.concerns)


def _image_alt_snapshot(image: ProductImage) -> dict[str, str]:
    return {f"images.{image.pk}.alt.{language}": getattr(image, f"alt_{language}") for language in LANGUAGES}


def _check_expected(snapshot: dict[str, Any], expected: dict[str, Any] | None) -> None:
    """``ProductInput.expected`` against the locked row's snapshot: a missing key (an image deleted since)
    or another value is ``ProductChanged``."""
    if not expected:
        return
    changed = [key for key, value in expected.items() if key not in snapshot or snapshot[key] != value]
    if changed:
        raise ProductChanged(changed)


def _apply_image_alt(
    images: Sequence[ProductImage], image_alt: dict[int, dict[str, str]] | None
) -> list[ProductImage]:
    """Set the alt leaves on the loaded ``images`` (404 for an image of another product); the changed rows."""
    if not image_alt:
        return []
    by_id = {image.pk: image for image in images}
    changed: list[ProductImage] = []
    for image_id, leaves in image_alt.items():
        image = by_id.get(image_id)
        if image is None:
            raise NotFound
        for language, value in leaves.items():
            setattr(image, f"alt_{language}", value.strip())
        changed.append(image)
    return changed


def _apply_billz(product: Product, row: BillzProduct) -> None:
    product.billz_id = row.billz_id
    product.billz_name = row.billz_name
    if row.volume is not None:  # None: Billz asserted no volume (no BILLZ_VOLUME_FIELD); keep the stored one
        product.volume = row.volume
    product.billz_price = row.price
    product.billz_synced_at = row.synced_at


def _apply_texts(product: Product, texts: dict[str, dict[str, str]]) -> None:
    for language, leaves in texts.items():
        for field, value in leaves.items():
            setattr(product, f"{field}_{language}", value)


def _check_active_rule(product: Product, image_count: int) -> None:
    """Contract §2.3: an active product needs a category and at least one image (and a sellable price)."""
    if product.status != enums.ProductStatus.ACTIVE:
        return
    errors: dict[str, list[Any]] = {}
    if product.category_id is None:
        errors["category"] = [
            field_error("required_for_active", N_("Faol mahsulot uchun kategoriyani tanlang."))
        ]
    if image_count == 0:
        errors["images"] = [field_error("required_for_active", LAST_IMAGE_OF_ACTIVE)]
    if product.price < MIN_PRICE:
        errors["price"] = [field_error("min_value", N_("Narx kamida 1 000 so‘m bo‘lsin."))]
    if errors:
        raise ValidationError(errors)


def _change_kind(before: dict[str, Any], after: dict[str, Any]) -> str:
    """Contract §2.3 priority: created > price_changed > activated/hidden > promo_added/removed > updated."""
    if before["price"] != after["price"]:
        return enums.ProductChangeKind.PRICE_CHANGED
    if before["status"] != after["status"]:
        return (
            enums.ProductChangeKind.ACTIVATED
            if after["status"] == enums.ProductStatus.ACTIVE
            else enums.ProductChangeKind.HIDDEN
        )
    if before["promo"] != after["promo"]:
        return (
            enums.ProductChangeKind.PROMO_ADDED if after["promo"] else enums.ProductChangeKind.PROMO_REMOVED
        )
    return enums.ProductChangeKind.UPDATED


def _set_last_change(product: Product, kind: str, actor: Any, before: dict[str, Any] | None) -> None:
    product.last_change_at = timeutils.now()
    product.last_change_kind = kind
    product.last_change_actor = actor
    if kind == enums.ProductChangeKind.PRICE_CHANGED and before is not None:
        product.last_change_old_price = before["price"]
        product.last_change_new_price = product.price
    else:
        product.last_change_old_price = None
        product.last_change_new_price = None


class BillzNotLive(Conflict):
    """409 ``conflict``: the Billz port is fake under the production settings (admin contract §2.3)."""

    default_detail = BILLZ_FAKE_MODE


def require_live_billz() -> None:
    """Refuse (``BillzNotLive``) every write of Billz-owned data while Billz is fake under the production
    settings (``core.integration_modes.fake_in_production("billz")``): online selling needs live Billz
    stock."""
    if integration_modes.fake_in_production("billz"):
        raise BillzNotLive(BILLZ_FAKE_MODE)


def create_product(data: ProductInput, *, actor: Any, request: Any = None) -> Product:
    """``POST products/`` → the created product (the active rule always fails here: no images yet)."""
    require_live_billz()
    if data.billz_product is None or data.price is None:
        raise ValueError("create_product needs the Billz product and the price")
    with transaction.atomic():
        product = Product(
            price=data.price,
            category=data.category,
            brand=data.brand,
            promo=bool(data.promo),
            status=data.status or enums.ProductStatus.HIDDEN,
            is_new_from_billz=False,
        )
        _apply_billz(product, data.billz_product)
        if data.texts:
            _apply_texts(product, data.texts)
        _apply_seo(product, data.seo)
        if data.slug:
            product.slug = data.slug
        _check_active_rule(product, image_count=0)
        _set_last_change(product, enums.ProductChangeKind.CREATED, actor, None)
        _save_product(product)
        ProductStock.objects.create(
            product=product, quantity=data.billz_product.stock, synced_at=data.billz_product.synced_at
        )
        _apply_attribute_sets(product, data)
        audit.record(
            action="product.created",
            entity_type="product",
            entity_id=str(product.pk),
            actor=actor,
            request=request,
            after={**product_snapshot(product), **_attribute_snapshot(product)},
        )
    return _reload_product(product.pk)


def update_product(product_id: int, data: ProductInput, *, actor: Any, request: Any = None) -> Product:
    """``PATCH products/{id}/``: fields optional, ``texts`` merged at leaf level, last_change by priority."""
    with transaction.atomic():
        product = (
            Product.objects.select_for_update(of=("self",))
            .select_related("category", "brand")
            .filter(pk=product_id)
            .first()
        )
        if product is None:
            raise NotFound
        images = list(product.images.order_by("position", "id"))
        before = product_snapshot(product, images)
        _check_expected(before, data.expected)
        attributes_before = _attribute_snapshot(product)
        if data.billz_product is not None and data.billz_product.billz_id != product.billz_id:
            require_live_billz()
            _apply_billz(product, data.billz_product)
            sync_stock(product, data.billz_product.stock, data.billz_product.synced_at)
        if data.texts:
            _apply_texts(product, data.texts)
        if data.price is not None:
            product.price = data.price
        if data.category_set:
            product.category = data.category
        if data.brand_set:
            product.brand = data.brand
        if data.promo is not None:
            product.promo = data.promo
        if data.status is not None:
            product.status = data.status
        if data.slug:
            product.slug = data.slug
        _apply_seo(product, data.seo)
        changed_images = _apply_image_alt(images, data.image_alt)
        _check_active_rule(product, image_count=len(images))
        after = product_snapshot(product, images)
        product.is_new_from_billz = False
        _set_last_change(product, _change_kind(before, after), actor, before)
        _save_product(product)
        for image in changed_images:
            image.save(update_fields=[*(f"alt_{language}" for language in LANGUAGES), "updated_at"])
        _apply_attribute_sets(product, data)
        diff_before, diff_after = _diff(
            {**before, **attributes_before}, {**after, **_attribute_snapshot(product)}
        )
        audit.record(
            action="product.updated",
            entity_type="product",
            entity_id=str(product.pk),
            actor=actor,
            request=request,
            before=diff_before,
            after=diff_after,
        )
    return _reload_product(product.pk)


def _reload_product(product_id: int) -> Product:
    product = selectors.get_product(product_id)
    if product is None:  # pragma: no cover - the row was just written in a committed savepoint
        raise NotFound
    return product


# --- product images -----------------------------------------------------------------------------------------


def _locked_product(product_id: int) -> Product:
    product = Product.objects.select_for_update(of=("self",)).filter(pk=product_id).first()
    if product is None:
        raise NotFound
    return product


def _touch_product(product_id: int) -> None:
    """A gallery change is a change of the product page: ``updated_at`` moves (the website's sitemap
    ``lastmod``, B-W1); ``last_change`` does not (contract §2.3)."""
    Product.objects.filter(pk=product_id).update(updated_at=timeutils.now())
    storefront.changed(storefront.PRODUCTS)


def _ordered_images(product: Product) -> list[ProductImage]:
    return list(product.images.order_by("position", "id"))


def _compact_positions(images: Sequence[ProductImage]) -> None:
    # One transaction; the unique (product, position) is DEFERRABLE INITIALLY DEFERRED, so intermediate
    # duplicates are fine until COMMIT.
    for position, image in enumerate(images):
        if image.position != position:
            ProductImage.objects.filter(pk=image.pk).update(position=position)
            image.position = position


def add_image(product_id: int, uploaded: Any, *, actor: Any, request: Any = None) -> ProductImage:
    """``POST products/{id}/images/``: re-encode, append last (≤ 8), audit ``product.image_added``."""
    processed = _process(uploaded, "file")
    with transaction.atomic():
        product = _locked_product(product_id)
        count = product.images.count()
        if count >= MAX_PRODUCT_IMAGES:
            raise ValidationError({"images": [field_error("max_items", N_("Ko‘pi bilan 8 ta rasm."))]})
        name = media_name("products", product.pk, processed.content, processed.extension)
        image = ProductImage(
            product=product,
            position=count,
            width=processed.width,
            height=processed.height,
            content_type=processed.content_type,
            size_bytes=len(processed.content),
            sha256=sha256(processed.content).hexdigest(),
            uploaded_by=actor,
        )
        image.file = ContentFile(processed.content, name=_basename(name))
        image.save()
        try:
            store_variants(image.file.storage, image.file.name, processed.content)
        except BaseException:
            image.file.storage.delete(image.file.name)  # the row rolls back: no orphan original
            raise
        _touch_product(product.pk)
        audit.record(
            action="product.image_added",
            entity_type="product",
            entity_id=str(product.pk),
            actor=actor,
            request=request,
            after={"image_id": image.pk, "position": image.position, "sha256": image.sha256},
        )
    return image


def update_image(
    product_id: int, image_id: int, *, alt: dict[str, str], actor: Any, request: Any = None
) -> ProductImage:
    """``PATCH products/{id}/images/{image_id}/``: merge the ``alt`` leaves; 404 for another product's image.

    A gallery change: ``updated_at`` of the product moves, ``last_change`` does not; audit
    ``product.image_updated`` with the changed ``images.{id}.alt.{language}`` keys."""
    with transaction.atomic():
        product = _locked_product(product_id)
        image = product.images.filter(pk=image_id).first()
        if image is None:
            raise NotFound
        before = _image_alt_snapshot(image)
        for language, value in alt.items():
            setattr(image, f"alt_{language}", value.strip())
        diff_before, diff_after = _diff(before, _image_alt_snapshot(image))
        if diff_after:
            image.save(update_fields=[*(f"alt_{language}" for language in LANGUAGES), "updated_at"])
            _touch_product(product.pk)
            audit.record(
                action="product.image_updated",
                entity_type="product",
                entity_id=str(product.pk),
                actor=actor,
                request=request,
                before=diff_before,
                after=diff_after,
            )
    return image


def delete_image(product_id: int, image_id: int, *, actor: Any, request: Any = None) -> None:
    """``DELETE products/{id}/images/{image_id}/``: 404 for another product's image, 409 for the last image
    of an active product; positions are compacted and the file removed after commit."""
    with transaction.atomic():
        product = _locked_product(product_id)
        images = _ordered_images(product)
        image = next((candidate for candidate in images if candidate.pk == image_id), None)
        if image is None:
            raise NotFound
        if product.status == enums.ProductStatus.ACTIVE and len(images) == 1:
            raise Conflict(LAST_IMAGE_OF_ACTIVE)
        remaining = [candidate for candidate in images if candidate.pk != image_id]
        position = image.position
        _delete_file_on_commit(image.file)
        _delete_renditions_on_commit(image.file.storage, image.renditions)
        image.delete()  # nulls ``image.pk``: the remaining list is computed above
        _compact_positions(remaining)
        _touch_product(product.pk)
        audit.record(
            action="product.image_deleted",
            entity_type="product",
            entity_id=str(product.pk),
            actor=actor,
            request=request,
            before={"image_id": image_id, "position": position},
        )


def _image_content(image: ProductImage) -> bytes:
    with image.file.storage.open(str(image.file.name), "rb") as handle:
        return bytes(handle.read())


def _rendition_entry(
    image: ProductImage, content: bytes, ratio: str, crop: renditions.Crop, mode: str
) -> dict[str, Any]:
    name = renditions.store(
        image.file.storage, str(image.file.name), content, renditions.as_ratio(ratio), crop, image.sha256
    )
    return {"crop": list(crop), "mode": mode, "name": name}


def set_image_renditions(
    product_id: int,
    image_id: int,
    changes: Mapping[str, Any],
    *,
    actor: Any,
    request: Any = None,
    mode: str = enums.RenditionMode.MANUAL,
    product_box: Any = None,
) -> ProductImage:
    """``PUT products/{id}/images/{image_id}/renditions/``: per shape a crop ``[x, y, w, h]`` (normalised),
    ``"auto"`` (framed on the known product box) or ``None`` (removed); a shape not named stays. 404 for
    another product's image; ``invalid_crop`` / ``crop_too_small`` per shape. The files are written before
    the row changes; replaced files are removed after commit. Audit ``product.image_renditions``."""
    image = ProductImage.objects.filter(pk=image_id, product_id=product_id).first()
    if image is None:
        raise NotFound
    content = _image_content(image)
    box = product_box if product_box is not None else image.product_box
    prepared: dict[str, Any] = {}
    errors: dict[str, list[Any]] = {}
    for ratio, value in changes.items():
        if ratio not in renditions.RATIOS:
            errors[ratio] = [field_error("invalid")]
            continue
        key = renditions.API_NAMES[renditions.as_ratio(ratio)]  # errors use the API's shape names
        if value is None:
            prepared[ratio] = None
            continue
        try:
            shape = renditions.as_ratio(ratio)
            entry_mode: str = mode
            if value == "auto":
                crop = renditions.auto_crop(shape, image.width, image.height, box)
                entry_mode = enums.RenditionMode.AUTO
            else:
                crop = renditions.check_crop(
                    shape, value, image.width, image.height, allow_padding=mode == enums.RenditionMode.AUTO
                )
        except renditions.CropError as exc:
            errors[key] = [field_error(exc.code, str(CROP_MESSAGES[exc.code]))]
            continue
        prepared[ratio] = (crop, entry_mode)
    if errors:
        raise ValidationError(errors)
    written: dict[str, Any] = {}
    for ratio, value in prepared.items():
        written[ratio] = (
            None if value is None else _rendition_entry(image, content, ratio, value[0], value[1])
        )
    with transaction.atomic():
        _locked_product(product_id)
        image = ProductImage.objects.select_for_update().filter(pk=image_id, product_id=product_id).first()
        if image is None:
            raise NotFound
        before = dict(image.renditions or {})
        after = dict(before)
        for ratio, entry in written.items():
            if entry is None:
                after.pop(ratio, None)
            else:
                after[ratio] = entry
        stale = renditions.names(before) - renditions.names(after)
        image.renditions = after
        fields = ["renditions", "updated_at"]
        if product_box is not None:
            image.product_box = list(product_box)
            fields.append("product_box")
        image.save(update_fields=fields)
        for name in stale:
            _delete_name_on_commit(image.file.storage, name)
        _touch_product(product_id)
        audit.record(
            action="product.image_renditions",
            entity_type="product",
            entity_id=str(product_id),
            actor=actor,
            request=request,
            before={"image_id": image.pk, "renditions": {k: v.get("crop") for k, v in before.items()}},
            after={"image_id": image.pk, "renditions": {k: v.get("crop") for k, v in after.items()}},
        )
    return image


def add_generated_image(
    product_id: int,
    content: bytes,
    *,
    source: str,
    derived_from_id: int | None,
    product_box: list[float] | None,
    crops: dict[str, renditions.Crop],
    make_main: bool,
    actor: Any,
    request: Any = None,
) -> ProductImage:
    """A scene accepted by staff becomes a new gallery image (the original stays): re-encoded like an
    upload, appended last or made the main image, with its renditions (``crops``) and the product box.
    ``max_items`` at 8 images. Audit ``product.image_added`` with ``source``."""
    processed = _process(content, "image")
    with transaction.atomic():
        product = _locked_product(product_id)
        images = _ordered_images(product)
        if len(images) >= MAX_PRODUCT_IMAGES:
            raise ValidationError({"images": [field_error("max_items", N_("Ko‘pi bilan 8 ta rasm."))]})
        name = media_name("products", product.pk, processed.content, processed.extension)
        image = ProductImage(
            product=product,
            position=len(images),
            width=processed.width,
            height=processed.height,
            content_type=processed.content_type,
            size_bytes=len(processed.content),
            sha256=sha256(processed.content).hexdigest(),
            uploaded_by=actor,
            source=source,
            derived_from_id=derived_from_id,
            product_box=product_box,
        )
        image.file = ContentFile(processed.content, name=_basename(name))
        image.save()
        storage = image.file.storage
        try:
            store_variants(storage, image.file.name, processed.content)
            image.renditions = {
                ratio: _rendition_entry(image, processed.content, ratio, crop, enums.RenditionMode.AUTO)
                for ratio, crop in crops.items()
            }
        except BaseException:
            renditions.delete(storage, image.renditions or {})
            delete_with_variants(storage, str(image.file.name))
            raise
        image.save(update_fields=["renditions"])
        if make_main:
            _compact_positions([image, *images])
        _touch_product(product.pk)
        audit.record(
            action="product.image_added",
            entity_type="product",
            entity_id=str(product.pk),
            actor=actor,
            request=request,
            after={
                "image_id": image.pk,
                "position": image.position,
                "sha256": image.sha256,
                "source": source,
            },
        )
    return image


def reorder_images(
    product_id: int, image_ids: Sequence[int], *, actor: Any, request: Any = None
) -> list[ProductImage]:
    """``PUT products/{id}/images/order/``: ``image_ids`` must be exactly the current set (``mismatch``)."""
    with transaction.atomic():
        product = _locked_product(product_id)
        images = _ordered_images(product)
        current = [image.pk for image in images]
        if sorted(image_ids) != sorted(current) or len(set(image_ids)) != len(image_ids):
            raise ValidationError({"image_ids": [field_error("mismatch")]})
        by_id = {image.pk: image for image in images}
        _compact_positions([by_id[image_id] for image_id in image_ids])
        if list(image_ids) != current:
            _touch_product(product.pk)
        audit.record(
            action="product.images_reordered",
            entity_type="product",
            entity_id=str(product.pk),
            actor=actor,
            request=request,
            before={"image_ids": current},
            after={"image_ids": list(image_ids)},
        )
        return _ordered_images(product)


# --- categories ---------------------------------------------------------------------------------------------


def _category_snapshot(category: Category) -> dict[str, Any]:
    return {
        "slug": category.slug,
        "name.uz": category.name_uz,
        "name.ru": category.name_ru,
        "name.en": category.name_en,
        "is_active": category.is_active,
        "position": category.position,
        "image": category.image.name or None,  # content-addressed: categories/<id>/<sha256[:16]>.<ext>
        **_seo_snapshot(category),
    }


def _store_category_image(category: Category, processed: ProcessedImage, stored: list[str]) -> None:
    """Store the re-encoded image under ``categories/<id>/<sha256[:16]>.<ext>`` (gap ADM-5.1); the previous
    file is removed after commit. The same bytes again change nothing (the name is content-addressed). The
    new name is appended to ``stored``: the caller removes it if its block raises (``_discard_on_error``)."""
    previous = category.image.name or ""
    name = media_name("categories", category.pk, processed.content, processed.extension)
    if previous == name:
        # nothing replaced; a variant that went missing (or predates the variants) is written again
        store_variants(category.image.storage, previous, processed.content)
        return
    category.image.save(_basename(name), ContentFile(processed.content, name=_basename(name)), save=False)
    stored.append(str(category.image.name))
    store_variants(category.image.storage, str(category.image.name), processed.content)
    category.save(update_fields=["image"])
    _delete_name_on_commit(category.image.storage, previous)


@contextmanager
def _discard_on_error(storage: Any) -> Iterator[list[str]]:
    """Yield a list the block appends the files it wrote to; if the block raises (its transaction rolls back,
    e.g. the audit write failed), those files and their variants are removed so no orphan stays in storage
    (review nit)."""
    stored: list[str] = []
    try:
        yield stored
    except BaseException:
        for name in stored:
            try:
                delete_with_variants(storage, name)
            except Exception:  # best effort: the original error matters more
                logger.warning("category image cleanup failed for %s", name, exc_info=True)
        raise


def _remove_category_image(category: Category) -> None:
    """Drop the stored image (``remove_image``); the file is removed after commit. No image: nothing."""
    if not category.image.name:
        return
    _delete_file_on_commit(category.image)
    category.image = ""  # a FieldFile is cleared by assigning its empty name
    category.save(update_fields=["image"])


def _next_position(model: type[Category] | type[Banner]) -> int:
    last = model.objects.order_by("-position").values_list("position", flat=True).first()
    return 0 if last is None else int(last) + 1


def create_category(
    slug: str,
    name: dict[str, str],
    *,
    is_active: bool = True,
    image: Any = None,
    seo: dict[str, dict[str, str]] | None = None,
    actor: Any,
    request: Any = None,
) -> Category:
    """``POST categories/``; ``image`` (optional upload, gap ADM-5.1) goes through ``core.images`` (the
    product-image limits) and is stored once the row has its id, in the same transaction."""
    processed = _process(image, "image") if image is not None else None
    with _discard_on_error(Category._meta.get_field("image").storage) as stored, transaction.atomic():
        _advisory_lock(CATEGORY_LOCK)
        category = Category(
            slug=slug,
            name_uz=name["uz"],
            name_ru=name.get("ru", ""),
            name_en=name.get("en", ""),
            is_active=is_active,
            position=_next_position(Category),
        )
        _apply_seo(category, seo)
        _save_unique(category.save, CATEGORY_SLUG_CONSTRAINT, "slug")
        if processed is not None:
            _store_category_image(category, processed, stored)
        audit.record(
            action="category.created",
            entity_type="category",
            entity_id=category.slug,
            actor=actor,
            request=request,
            after=_category_snapshot(category),
        )
    return _reload_category(category.slug)


def update_category(
    category: Category,
    *,
    name: dict[str, str] | None = None,
    is_active: bool | None = None,
    image: Any = None,
    remove_image: bool = False,
    seo: dict[str, dict[str, str]] | None = None,
    actor: Any,
    request: Any = None,
) -> Category:
    """``PATCH categories/{slug}/``: ``image`` replaces the stored one (the old file is removed after commit),
    ``remove_image`` drops it (gap ADM-5.1); the serializer refuses both at once."""
    if image is not None and remove_image:
        raise ValueError("Either a new image or remove_image, not both")
    processed = _process(image, "image") if image is not None else None
    with _discard_on_error(Category._meta.get_field("image").storage) as stored, transaction.atomic():
        locked = Category.objects.select_for_update().get(pk=category.pk)
        before = _category_snapshot(locked)
        for language, value in (name or {}).items():
            setattr(locked, f"name_{language}", value)
        if is_active is not None:
            locked.is_active = is_active
        _apply_seo(locked, seo)
        locked.save()
        if processed is not None:
            _store_category_image(locked, processed, stored)
        elif remove_image:
            _remove_category_image(locked)
        diff_before, diff_after = _diff(before, _category_snapshot(locked))
        audit.record(
            action="category.updated",
            entity_type="category",
            entity_id=locked.slug,
            actor=actor,
            request=request,
            before=diff_before,
            after=diff_after,
        )
    return _reload_category(locked.slug)


def delete_category(category: Category, *, actor: Any, request: Any = None) -> None:
    """409 ``conflict`` while products reference it; banner links to it fall back to ``none``."""
    with transaction.atomic():
        _advisory_lock(CATEGORY_LOCK)
        locked = Category.objects.select_for_update().get(pk=category.pk)
        if locked.products.exists():
            raise Conflict(CATEGORY_HAS_PRODUCTS)
        Banner.objects.filter(link_category=locked).update(
            link_kind=enums.BannerLinkKind.NONE, link_category=None, updated_at=timeutils.now()
        )
        storefront.changed(storefront.BANNERS)
        snapshot = _category_snapshot(locked)
        _delete_file_on_commit(locked.image)
        locked.delete()
        for position, remaining in enumerate(Category.objects.order_by("position", "id")):
            if remaining.position != position:
                Category.objects.filter(pk=remaining.pk).update(position=position)
                storefront.changed(storefront.CATEGORIES)
        audit.record(
            action="category.deleted",
            entity_type="category",
            entity_id=snapshot["slug"],
            actor=actor,
            request=request,
            before=snapshot,
        )


def reorder_categories(slugs: Sequence[str], *, actor: Any, request: Any = None) -> list[Category]:
    with transaction.atomic():
        _advisory_lock(CATEGORY_LOCK)
        current = list(Category.objects.order_by("position", "id").values_list("slug", flat=True))
        if sorted(slugs) != sorted(current) or len(set(slugs)) != len(slugs):
            raise ValidationError({"slugs": [field_error("mismatch")]})
        for position, slug in enumerate(slugs):
            Category.objects.filter(slug=slug).update(position=position)
        storefront.changed(storefront.CATEGORIES)
        audit.record(
            action="category.reordered",
            entity_type="category",
            entity_id="",
            actor=actor,
            request=request,
            before={"slugs": current},
            after={"slugs": list(slugs)},
        )
    return list(selectors.category_queryset())


def _reload_category(slug: str) -> Category:
    return selectors.category_queryset().get(slug=slug)


# --- product attributes: brands, skin types, concerns (B2) -------------------------------------------------


@dataclass(frozen=True, slots=True)
class AttributeKind:
    """What differs between the three attribute lists: the model, the audit entity (``<entity>.created`` …)
    and the advisory lock that serializes their position writes."""

    model: type[ProductAttribute]
    entity: str
    lock: str


BRANDS = AttributeKind(Brand, "brand", "catalog_brand_position")
SKIN_TYPES = AttributeKind(SkinType, "skin_type", "catalog_skintype_position")
CONCERNS = AttributeKind(SkinConcern, "concern", "catalog_skinconcern_position")


def _attribute_row_snapshot(row: ProductAttribute) -> dict[str, Any]:
    return {
        "slug": row.slug,
        "name.uz": row.name_uz,
        "name.ru": row.name_ru,
        "name.en": row.name_en,
        "is_active": row.is_active,
        "position": row.position,
    }


def _slug_constraint(kind: AttributeKind) -> str:
    return f"{kind.model._meta.db_table}_slug_key"


def create_attribute(
    kind: AttributeKind,
    slug: str,
    name: dict[str, str],
    *,
    is_active: bool = True,
    actor: Any,
    request: Any = None,
) -> ProductAttribute:
    """``POST brands/`` | ``skin-types/`` | ``concerns/``: appended after the last position."""
    with transaction.atomic():
        _advisory_lock(kind.lock)
        last = kind.model.objects.order_by("-position").values_list("position", flat=True).first()
        row = kind.model(
            slug=slug,
            name_uz=name["uz"],
            name_ru=name.get("ru", ""),
            name_en=name.get("en", ""),
            is_active=is_active,
            position=0 if last is None else int(last) + 1,
        )
        _save_unique(row.save, _slug_constraint(kind), "slug")
        audit.record(
            action=f"{kind.entity}.created",
            entity_type=kind.entity,
            entity_id=row.slug,
            actor=actor,
            request=request,
            after=_attribute_row_snapshot(row),
        )
    return _reload_attribute(kind, row.slug)


def update_attribute(
    kind: AttributeKind,
    row: ProductAttribute,
    *,
    name: dict[str, str] | None = None,
    is_active: bool | None = None,
    actor: Any,
    request: Any = None,
) -> ProductAttribute:
    """``PATCH``: the slug is immutable (the storefront filters link to it); ``name`` merges per language."""
    with transaction.atomic():
        locked = kind.model.objects.select_for_update().get(pk=row.pk)
        before = _attribute_row_snapshot(locked)
        for language, value in (name or {}).items():
            setattr(locked, f"name_{language}", value)
        if is_active is not None:
            locked.is_active = is_active
        locked.save()
        diff_before, diff_after = _diff(before, _attribute_row_snapshot(locked))
        audit.record(
            action=f"{kind.entity}.updated",
            entity_type=kind.entity,
            entity_id=locked.slug,
            actor=actor,
            request=request,
            before=diff_before,
            after=diff_after,
        )
    return _reload_attribute(kind, locked.slug)


def delete_attribute(kind: AttributeKind, row: ProductAttribute, *, actor: Any, request: Any = None) -> None:
    """A brand that products still use is 409 ``brand_in_use``; a skin type / concern is first detached from
    its products (the audit row records how many)."""
    with transaction.atomic():
        _advisory_lock(kind.lock)
        locked = kind.model.objects.select_for_update().get(pk=row.pk)
        snapshot = _attribute_row_snapshot(locked)
        if kind is BRANDS:
            if Product.objects.filter(brand=locked).exists():
                raise Conflict(BRAND_IN_USE, code=BRAND_IN_USE_CODE)
        else:
            through = getattr(Product, "skin_types" if kind is SKIN_TYPES else "concerns").through
            column = "skintype" if kind is SKIN_TYPES else "skinconcern"
            detached, _ = through.objects.filter(**{f"{column}_id": locked.pk}).delete()
            snapshot["detached_products"] = detached
        locked.delete()
        for position, remaining in enumerate(kind.model.objects.order_by("position", "id")):
            if remaining.position != position:
                kind.model.objects.filter(pk=remaining.pk).update(position=position)
        storefront.changed(storefront.PRODUCTS)
        audit.record(
            action=f"{kind.entity}.deleted",
            entity_type=kind.entity,
            entity_id=snapshot["slug"],
            actor=actor,
            request=request,
            before=snapshot,
        )


def reorder_attributes(
    kind: AttributeKind, slugs: Sequence[str], *, actor: Any, request: Any = None
) -> list[ProductAttribute]:
    with transaction.atomic():
        _advisory_lock(kind.lock)
        current = list(kind.model.objects.order_by("position", "id").values_list("slug", flat=True))
        if sorted(slugs) != sorted(current) or len(set(slugs)) != len(slugs):
            raise ValidationError({"slugs": [field_error("mismatch")]})
        for position, slug in enumerate(slugs):
            kind.model.objects.filter(slug=slug).update(position=position)
        storefront.changed(storefront.PRODUCTS)
        audit.record(
            action=f"{kind.entity}.reordered",
            entity_type=kind.entity,
            entity_id="",
            actor=actor,
            request=request,
            before={"slugs": current},
            after={"slugs": list(slugs)},
        )
    return list(selectors.attribute_queryset(kind.model))


def _reload_attribute(kind: AttributeKind, slug: str) -> ProductAttribute:
    row: ProductAttribute = selectors.attribute_queryset(kind.model).get(slug=slug)
    return row


# --- banners ------------------------------------------------------------------------------------------------


@dataclass(slots=True)
class BannerInput:
    """Validated body of ``POST banners/`` / ``PATCH banners/{id}/`` (unset keys stay ``None``).

    ``link`` is already resolved: ``kind`` plus the target rows (the serializer checked they exist) or the
    validated https URL (kind ``url``, decision GC-3).
    """

    title: dict[str, str] | None = None
    link_kind: str | None = None
    link_product: Product | None = None
    link_category: Category | None = None
    link_url: str = ""
    is_active: bool | None = None
    starts_at: Any = None
    starts_at_set: bool = False
    ends_at: Any = None
    ends_at_set: bool = False


def _banner_snapshot(banner: Banner) -> dict[str, Any]:
    return {
        "title.uz": banner.title_uz,
        "title.ru": banner.title_ru,
        "title.en": banner.title_en,
        "image": banner.image.name,
        "link.kind": banner.link_kind,
        "link.product_id": banner.link_product_id,
        "link.category": banner.link_category.slug
        if banner.link_category_id and banner.link_category
        else None,
        "link.url": banner.link_url or None,
        "is_active": banner.is_active,
        "starts_at": banner.starts_at,
        "ends_at": banner.ends_at,
        "position": banner.position,
    }


def _apply_banner(banner: Banner, data: BannerInput) -> None:
    for language, value in (data.title or {}).items():
        setattr(banner, f"title_{language}", value)
    if data.link_kind is not None:
        banner.link_kind = data.link_kind
        banner.link_product = data.link_product if data.link_kind == enums.BannerLinkKind.PRODUCT else None
        banner.link_category = data.link_category if data.link_kind == enums.BannerLinkKind.CATEGORY else None
        banner.link_url = data.link_url if data.link_kind == enums.BannerLinkKind.URL else ""
    if data.is_active is not None:
        banner.is_active = data.is_active
    if data.starts_at_set:
        banner.starts_at = data.starts_at
    if data.ends_at_set:
        banner.ends_at = data.ends_at


def _store_banner_image(banner: Banner, processed: ProcessedImage) -> None:
    previous = banner.image.name
    name = media_name("banners", banner.pk, processed.content, processed.extension)
    banner.image_width = processed.width
    banner.image_height = processed.height
    # Django 6.1 derives the dimension fields from the *content* object: it needs a name to count as a file.
    banner.image.save(_basename(name), ContentFile(processed.content, name=_basename(name)), save=True)
    try:
        store_variants(banner.image.storage, str(banner.image.name), processed.content)
    except BaseException:
        banner.image.storage.delete(str(banner.image.name))  # the row rolls back: no orphan original
        raise
    if previous and previous != banner.image.name:
        _delete_name_on_commit(banner.image.storage, previous)


def create_banner(data: BannerInput, image: Any, *, actor: Any, request: Any = None) -> Banner:
    """``POST banners/``: two steps in one transaction — insert without a file, then store it under the id."""
    processed = _process(image, "image")
    with transaction.atomic():
        _advisory_lock(BANNER_LOCK)
        banner = Banner(
            position=_next_position(Banner), image_width=processed.width, image_height=processed.height
        )
        _apply_banner(banner, data)
        banner.save()
        _store_banner_image(banner, processed)
        audit.record(
            action="banner.created",
            entity_type="banner",
            entity_id=str(banner.pk),
            actor=actor,
            request=request,
            after=_banner_snapshot(banner),
        )
    return _reload_banner(banner.pk)


def update_banner(
    banner: Banner, data: BannerInput, image: Any = None, *, actor: Any, request: Any = None
) -> Banner:
    processed = _process(image, "image") if image is not None else None
    with transaction.atomic():
        locked = (
            Banner.objects.select_for_update(of=("self",)).select_related("link_category").get(pk=banner.pk)
        )
        before = _banner_snapshot(locked)
        _apply_banner(locked, data)
        locked.save()
        if processed is not None:
            _store_banner_image(locked, processed)
        diff_before, diff_after = _diff(before, _banner_snapshot(locked))
        audit.record(
            action="banner.updated",
            entity_type="banner",
            entity_id=str(locked.pk),
            actor=actor,
            request=request,
            before=diff_before,
            after=diff_after,
        )
    return _reload_banner(locked.pk)


def delete_banner(banner: Banner, *, actor: Any, request: Any = None) -> None:
    with transaction.atomic():
        _advisory_lock(BANNER_LOCK)
        locked = (
            Banner.objects.select_for_update(of=("self",)).select_related("link_category").get(pk=banner.pk)
        )
        snapshot = _banner_snapshot(locked)
        _delete_file_on_commit(locked.image)
        locked.delete()
        for position, remaining in enumerate(Banner.objects.order_by("position", "id")):
            if remaining.position != position:
                Banner.objects.filter(pk=remaining.pk).update(position=position)
                storefront.changed(storefront.BANNERS)
        audit.record(
            action="banner.deleted",
            entity_type="banner",
            entity_id=str(banner.pk),
            actor=actor,
            request=request,
            before=snapshot,
        )


def reorder_banners(ids: Sequence[int], *, actor: Any, request: Any = None) -> list[Banner]:
    with transaction.atomic():
        _advisory_lock(BANNER_LOCK)
        current = list(Banner.objects.order_by("position", "id").values_list("id", flat=True))
        if sorted(ids) != sorted(current) or len(set(ids)) != len(ids):
            raise ValidationError({"ids": [field_error("mismatch")]})
        for position, banner_id in enumerate(ids):
            Banner.objects.filter(pk=banner_id).update(position=position)
        storefront.changed(storefront.BANNERS)
        audit.record(
            action="banner.reordered",
            entity_type="banner",
            entity_id="",
            actor=actor,
            request=request,
            before={"ids": current},
            after={"ids": list(ids)},
        )
    return list(selectors.banner_queryset())


def _reload_banner(banner_id: int) -> Banner:
    return selectors.banner_queryset().get(pk=banner_id)


# --- Billz-owned data ---------------------------------------------------------------------------------------


def sync_stock(product: Product, quantity: int, synced_at: Any) -> bool:
    """Write the Billz stock of ``product`` read at ``synced_at``; returns whether the quantity changed.

    ``ProductStock.synced_at`` never moves backwards: a read older than the stored one (an import whose
    listing began before a newer single-product lookup wrote the row) changes nothing — neither the quantity
    nor ``synced_at``, so availability and the settlement of sold units (``commerce``) keep the newer read.
    A read at the same instant or later is written (the row is touched even when the quantity is unchanged).
    The compare and the write run under the stock row's lock, so two concurrent writers cannot interleave.

    The last layer of the fake-Billz guard: refused while Billz is fake under the production settings.
    """
    require_live_billz()
    stock, created = ProductStock.objects.get_or_create(
        product=product, defaults={"quantity": quantity, "synced_at": synced_at}
    )
    if created:
        return True
    not_newer = Q(synced_at__isnull=True)
    if synced_at is not None:
        not_newer |= Q(synced_at__lte=synced_at)
    with transaction.atomic():
        previous = (
            ProductStock.objects.select_for_update()
            .filter(not_newer, pk=stock.pk)
            .values_list("quantity", flat=True)
            .first()
        )
        if previous is None:
            logger.info(
                "billz.stock_read_skipped product_id=%s: a newer read is stored (this read at %s)",
                product.pk,
                synced_at.isoformat() if synced_at is not None else "-",
            )
            return False
        ProductStock.objects.filter(pk=stock.pk).update(quantity=quantity, synced_at=synced_at)
    # A newer read changes availability even with the same quantity: sold units Billz has now seen stop
    # counting against it (commerce.selectors), so every stored read marks the products stale.
    storefront.changed(storefront.PRODUCTS)
    return previous != quantity


def upsert_from_billz(row: BillzProduct) -> UpsertOutcome:
    """The import's upsert by ``billz_id`` (contract §2.3).

    New → ``hidden`` with ``is_new_from_billz=True``, ``price = billz price or 0``, empty texts, no images.
    Existing → only ``billz_name``, ``volume``, ``billz_price``, ``billz_synced_at`` and the stock row change
    (``volume`` only when Billz asserts one: ``row.volume is None`` leaves it alone); texts, images, price,
    status, promo, ``last_change`` and ``updated_at`` are never touched.
    """
    require_live_billz()
    with transaction.atomic():
        product = Product.objects.select_for_update(of=("self",)).filter(billz_id=row.billz_id).first()
        if product is None:
            product = Product(price=row.price or 0, status=enums.ProductStatus.HIDDEN, is_new_from_billz=True)
            _apply_billz(product, row)
            product.save()
            ProductStock.objects.create(product=product, quantity=row.stock, synced_at=row.synced_at)
            return "created"
        changed = (
            product.billz_name != row.billz_name
            or (row.volume is not None and product.volume != row.volume)
            or product.billz_price != row.price
        )
        fields: dict[str, Any] = {
            "billz_name": row.billz_name,
            "billz_price": row.price,
            "billz_synced_at": row.synced_at,
        }
        if row.volume is not None:  # None = not asserted (no BILLZ_VOLUME_FIELD): never blank a stored volume
            fields["volume"] = row.volume
        Product.objects.filter(pk=product.pk).update(**fields)
        if changed:
            storefront.changed(*catalog_storefront.PRODUCT_TAGS)
        stock_changed = sync_stock(product, row.stock, row.synced_at)
        return "updated" if changed or stock_changed else "unchanged"


# Audit reason of a product hidden by the reconciliation (docs/integrations/billz.md "Full sync").
BILLZ_MISSING_REASON = "billz_missing: Billz no longer lists this product (daily full sync)"


# A full sync may always hide this many products, whatever the share (a few discontinued items a day).
HIDE_ALWAYS_ALLOWED = 3


class TooManyMissing(BillzListingIncomplete):
    """Billz no longer lists an implausibly large share of the active catalog: nothing is hidden."""


def _changed_since(product: Product, instant: datetime) -> bool:
    stamps = (product.created_at, product.updated_at, product.billz_synced_at)
    return any(stamp is not None and stamp >= instant for stamp in stamps)


def hide_missing_from_billz(
    listed: Collection[str], *, min_ratio: float = 1.0, listed_at: datetime | None = None
) -> list[int]:
    """The full sync's reconciliation: every **active** product whose ``billz_id`` is not in ``listed`` (the
    complete Billz listing) becomes ``hidden``; returns their ids. Products are never deleted, so a product
    Billz lists again keeps its texts, images and history and staff re-activate it.

    Second plausibility guard (the first is the adapter's, on Billz's own count): when more than
    ``max(HIDE_ALWAYS_ALLOWED, (1 − min_ratio) × active products)`` would be hidden — e.g. the catalog's
    Billz ids are not the barcodes Billz lists, or the wrong shop is configured — :class:`TooManyMissing` is
    raised and nothing is hidden.

    Hiding is an admin-owned change made by the system: ``last_change`` = ``hidden`` without an actor and the
    ``product.updated`` audit row (``status`` diff, actor ``system``) with :data:`BILLZ_MISSING_REASON`. Each
    product is hidden in its own transaction under its row lock (an admin edit in between wins: the row is
    re-read). The caller guarantees ``listed`` is complete (``BillzPort.iter_products("full")``).

    ``listed_at`` (when the listing started being read): a product created, edited or looked up in Billz at
    or after that instant is never hidden — the listing could not contain it (staff created and activated it
    while the run was paging, review B12); the next daily full sync judges it.
    """
    require_live_billz()
    wanted = frozenset(listed)
    hidden: list[int] = []
    active = Product.objects.filter(status=enums.ProductStatus.ACTIVE)
    missing = active.exclude(billz_id__in=wanted)
    if listed_at is not None:
        missing = missing.exclude(
            Q(created_at__gte=listed_at) | Q(updated_at__gte=listed_at) | Q(billz_synced_at__gte=listed_at)
        )
    candidates = list(missing.order_by("id").values_list("pk", flat=True))
    total = active.count()
    allowed = max(HIDE_ALWAYS_ALLOWED, total - math.ceil(round(total * min_ratio, 6)))
    if len(candidates) > allowed:
        raise TooManyMissing(
            f"Billz no longer lists {len(candidates)} active products; refusing to hide more than {allowed} "
            "in one run"
        )
    for product_id in candidates:
        with transaction.atomic():
            product = (
                Product.objects.select_for_update(of=("self",))
                .select_related("category")
                .filter(pk=product_id, status=enums.ProductStatus.ACTIVE)
                .first()
            )
            if product is None or product.billz_id in wanted:
                continue
            if listed_at is not None and _changed_since(product, listed_at):
                continue  # created, edited or looked up after the listing started: not this run's to judge
            before = product_snapshot(product)
            product.status = enums.ProductStatus.HIDDEN
            _set_last_change(product, enums.ProductChangeKind.HIDDEN, None, before)
            product.save()
            diff_before, diff_after = _diff(before, product_snapshot(product))
            audit.record(
                action="product.updated",
                entity_type="product",
                entity_id=str(product.pk),
                before=diff_before,
                after=diff_after,
                reason=BILLZ_MISSING_REASON,
            )
            hidden.append(product.pk)
    if hidden:
        logger.warning("Billz full sync hid %d products Billz no longer lists: %s", len(hidden), hidden)
    return hidden


def import_products(rows: Iterable[BillzProduct]) -> dict[str, int]:
    """Upsert every row; returns the contract §2.14 result counters (used by tests and the task)."""
    counters = {"created": 0, "updated": 0, "unchanged": 0, "new_from_billz": 0}
    for row in rows:
        outcome = upsert_from_billz(row)
        counters[outcome] += 1
        if outcome == "created":
            counters["new_from_billz"] += 1
    return counters


# --- the landing's hand-picked sections (admin «Bosh sahifa») ---------------------------------------------

HOME_PICKS_LOCK = "catalog_home_picks"
HOME_PICK_MESSAGES: dict[str, str] = {
    enums.HomePickIssue.HIDDEN: N_("«%(name)s» saytda ko‘rinmaydi."),
    enums.HomePickIssue.NO_IMAGE: N_("«%(name)s» rasmsiz: karuselga rasmi bor mahsulot qo‘ying."),
    enums.HomePickIssue.NOT_PROMO: N_("«%(name)s» aksiyada emas."),
}


def _pick_targets(section: str, refs: Sequence[str]) -> list[tuple[int, str, str | None]]:
    """``(pk, name, issue)`` per ref, in order: product ids, or category slugs for ``categories``. An unknown
    ref is a ``does_not_exist`` error."""
    if section == enums.HomeSectionKey.CATEGORIES:
        categories = {row.slug: row for row in Category.objects.filter(slug__in=refs)}
        if set(refs) - set(categories):
            raise ValidationError({"ids": [field_error("does_not_exist")]})
        category_issues = selectors.category_pick_issues(refs)
        return [(categories[ref].pk, categories[ref].name_uz, category_issues[ref]) for ref in refs]
    ids = [int(ref) for ref in refs if ref.isdigit()]
    names = dict(Product.objects.filter(pk__in=ids).values_list("pk", "name_uz"))
    if len(ids) != len(refs) or set(ids) - set(names):
        raise ValidationError({"ids": [field_error("does_not_exist")]})
    issues = selectors.product_pick_issues(section, ids)
    return [(pk, names[pk], issues[pk]) for pk in ids]


def set_home_picks(section: str, refs: Sequence[str], *, actor: Any, request: Any = None) -> list[str]:
    """Replaces ``section``'s picks with ``refs`` in that order (product ids, or category slugs for
    ``categories``); an empty list makes the section automatic again. Refuses a pick that could not show on
    the landing now (hidden, no photo for the carousel, not on promo for the promo rail), so staff save only
    what customers will see. Audited as ``home_section.saved``. Returns the saved refs."""
    if section not in HOME_PICK_LIMITS:
        raise ValueError(f"{section!r} is not a catalog home section")
    limit = HOME_PICK_LIMITS[section]
    if len(refs) > limit:
        raise ValidationError({"ids": [field_error("max_items", limit=limit)]})
    if len(set(refs)) != len(refs):
        raise ValidationError({"ids": [field_error("invalid", N_("Har bir element bir marta tanlansin."))]})
    targets = _pick_targets(section, refs)
    problems = [
        field_error("home_pick_unavailable", HOME_PICK_MESSAGES[issue] % {"name": name})
        for _, name, issue in targets
        if issue is not None
    ]
    if problems:
        raise ValidationError({"ids": problems})
    field = "category_id" if section == enums.HomeSectionKey.CATEGORIES else "product_id"
    with transaction.atomic():
        _advisory_lock(HOME_PICKS_LOCK)
        before = [
            _pick_ref(pick) for pick in HomePick.objects.filter(section=section).select_related("category")
        ]
        HomePick.objects.filter(section=section).delete()
        storefront.changed(storefront.HOME)
        HomePick.objects.bulk_create(
            HomePick(section=section, position=position, **{field: pk})
            for position, (pk, _, _) in enumerate(targets)
        )
        audit.record(
            action="home_section.saved",
            entity_type="home_section",
            entity_id=section,
            actor=actor,
            request=request,
            before={"ids": before},
            after={"ids": list(refs)},
        )
    return list(refs)


def _pick_ref(pick: HomePick) -> str:
    return pick.category.slug if pick.category is not None else str(pick.product_id)
