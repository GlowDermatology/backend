"""Customer tags (admin contract §2.6): the tag list staff maintain (create, edit, delete, reorder) and
the tags set on a customer. Every write is audited (``customer_tag.*`` for the list, ``customer.tags_set``
for a customer)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from django.db import IntegrityError, connection, transaction
from rest_framework.exceptions import NotFound, ValidationError

from glowderma.accounts.models import Customer
from glowderma.core import audit
from glowderma.core.api.exceptions import field_error
from glowderma.customers import selectors
from glowderma.customers.models import CustomerTag, CustomerTagLink

POSITION_LOCK = "customers_tag_position"
MAX_CUSTOMER_TAGS = 20


def _advisory_lock(key: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [key])


def _snapshot(tag: CustomerTag) -> dict[str, Any]:
    return {
        "slug": tag.slug,
        "name.uz": tag.name_uz,
        "name.ru": tag.name_ru,
        "name.en": tag.name_en,
        "color": tag.color,
        "position": tag.position,
    }


def create_tag(
    slug: str, name: dict[str, str], color: str, *, actor: Any, request: Any = None
) -> CustomerTag:
    """``POST customer-tags/``: appended after the last position; a taken slug is 400 ``unique``."""
    with transaction.atomic():
        _advisory_lock(POSITION_LOCK)
        last = CustomerTag.objects.order_by("-position").values_list("position", flat=True).first()
        tag = CustomerTag(
            slug=slug,
            name_uz=name["uz"],
            name_ru=name.get("ru", ""),
            name_en=name.get("en", ""),
            color=color,
            position=0 if last is None else int(last) + 1,
        )
        try:
            with transaction.atomic():
                tag.save()
        except IntegrityError as exc:
            if "slug" not in str(exc):
                raise
            raise ValidationError({"slug": [field_error("unique")]}) from exc
        audit.record(
            action="customer_tag.created",
            entity_type="customer_tag",
            entity_id=tag.slug,
            actor=actor,
            request=request,
            after=_snapshot(tag),
        )
    return tag


def update_tag(
    tag: CustomerTag,
    *,
    name: dict[str, str] | None = None,
    color: str | None = None,
    actor: Any,
    request: Any = None,
) -> CustomerTag:
    """``PATCH customer-tags/{id}/``: the slug never changes; ``name`` merges per language."""
    with transaction.atomic():
        locked = CustomerTag.objects.select_for_update().get(pk=tag.pk)
        before = _snapshot(locked)
        for language, value in (name or {}).items():
            setattr(locked, f"name_{language}", value)
        if color is not None:
            locked.color = color
        locked.save()
        after = _snapshot(locked)
        changed = [key for key in after if before.get(key) != after[key]]
        audit.record(
            action="customer_tag.updated",
            entity_type="customer_tag",
            entity_id=locked.slug,
            actor=actor,
            request=request,
            before={key: before[key] for key in changed},
            after={key: after[key] for key in changed},
        )
    return locked


def delete_tag(tag: CustomerTag, *, actor: Any, request: Any = None) -> None:
    """``DELETE customer-tags/{id}/``: detaches the tag from its customers, then deletes it (positions are
    compacted); the audit row records how many customers lost it."""
    with transaction.atomic():
        _advisory_lock(POSITION_LOCK)
        locked = CustomerTag.objects.select_for_update().get(pk=tag.pk)
        snapshot = _snapshot(locked)
        detached = CustomerTagLink.objects.filter(tag=locked).count()
        locked.delete()  # the links cascade
        for position, remaining in enumerate(CustomerTag.objects.order_by("position", "id")):
            if remaining.position != position:
                CustomerTag.objects.filter(pk=remaining.pk).update(position=position)
        audit.record(
            action="customer_tag.deleted",
            entity_type="customer_tag",
            entity_id=snapshot["slug"],
            actor=actor,
            request=request,
            before={**snapshot, "detached_customers": detached},
        )


def reorder_tags(slugs: Sequence[str], *, actor: Any, request: Any = None) -> list[CustomerTag]:
    """``PUT customer-tags/order/``: ``slugs`` is every current slug in the new order (else ``mismatch``)."""
    with transaction.atomic():
        _advisory_lock(POSITION_LOCK)
        current = list(CustomerTag.objects.order_by("position", "id").values_list("slug", flat=True))
        if sorted(slugs) != sorted(current) or len(set(slugs)) != len(slugs):
            raise ValidationError({"slugs": [field_error("mismatch")]})
        for position, slug in enumerate(slugs):
            CustomerTag.objects.filter(slug=slug).update(position=position)
        audit.record(
            action="customer_tag.reordered",
            entity_type="customer_tag",
            entity_id="",
            actor=actor,
            request=request,
            before={"slugs": current},
            after={"slugs": list(slugs)},
        )
    return list(selectors.customer_tags())


def set_customer_tags(
    customer_id: int, tag_ids: Sequence[int], *, actor: Any, request: Any = None
) -> list[CustomerTag]:
    """``PUT customers/{id}/tags/``: the customer carries exactly ``tag_ids`` afterwards (duplicates
    collapse). An unknown id is 400 ``does_not_exist`` on ``tag_ids``; an unknown customer is 404."""
    wanted = list(dict.fromkeys(tag_ids))
    with transaction.atomic():
        if not Customer.objects.select_for_update().filter(pk=customer_id).exists():
            raise NotFound
        found = {tag.pk: tag for tag in CustomerTag.objects.filter(pk__in=wanted)}
        if len(found) != len(wanted):
            raise ValidationError({"tag_ids": [field_error("does_not_exist")]})
        before = set(
            CustomerTagLink.objects.filter(customer_id=customer_id).values_list("tag__slug", flat=True)
        )
        CustomerTagLink.objects.filter(customer_id=customer_id).exclude(tag_id__in=wanted).delete()
        CustomerTagLink.objects.bulk_create(
            [CustomerTagLink(customer_id=customer_id, tag_id=pk) for pk in wanted], ignore_conflicts=True
        )
        after = {found[pk].slug for pk in wanted}
        if before != after:
            audit.record(
                action="customer.tags_set",
                entity_type="customer",
                entity_id=str(customer_id),
                actor=actor,
                request=request,
                before={"tags": sorted(before)},
                after={"tags": sorted(after)},
            )
    return selectors.customer_tags_of(customer_id)


__all__ = [
    "MAX_CUSTOMER_TAGS",
    "create_tag",
    "delete_tag",
    "reorder_tags",
    "set_customer_tags",
    "update_tag",
]
