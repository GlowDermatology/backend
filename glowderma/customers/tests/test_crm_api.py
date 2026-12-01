"""Admin customer card CRM (contract §2.6): the appointment history, staff notes, customer tags, the card's
``tags`` and the list's ``tag`` filter."""

from datetime import timedelta
from typing import Any

import pytest
from django.conf import settings
from rest_framework.test import APIClient

from glowderma.accounts import tokens
from glowderma.accounts.models import StaffUser
from glowderma.accounts.tests.factories import AuthSessionFactory, CustomerFactory, StaffUserFactory
from glowderma.appointments.tests.factories import AppointmentFactory
from glowderma.core import audit_scopes, enums, timeutils
from glowderma.core.models import AuditEntry
from glowderma.customers import services
from glowderma.customers.models import CustomerNote, CustomerTag, CustomerTagLink
from glowderma.customers.tests.factories import (
    CustomerNoteFactory,
    CustomerTagFactory,
    CustomerTagLinkFactory,
)

pytestmark = pytest.mark.django_db
BASE = "/api/v1/admin/"


def client_for(user: StaffUser) -> APIClient:
    access, _ = tokens.issue_access(AuthSessionFactory.create(staff=user))
    client = APIClient()
    client.default_format = "json"
    client.credentials(
        HTTP_AUTHORIZATION=f"Bearer {access}", HTTP_X_GD_INTERNAL_SECRET=settings.INTERNAL_API_SECRET
    )
    return client


def codes(response: Any) -> list[tuple[str | None, str]]:
    return [(e["field"], e["code"]) for e in response.json()["errors"]]


def actions() -> list[str]:
    return list(AuditEntry.objects.order_by("id").values_list("action", flat=True))


# --- appointments ----------------------------------------------------------------------------------


def test_the_appointment_history_is_newest_first_and_paginated(staff_client: APIClient) -> None:
    customer = CustomerFactory.create()
    now = timeutils.now()
    rows = [
        AppointmentFactory.create(customer=customer, start=now + timedelta(days=offset))
        for offset in (-5, 3, 1)
    ]
    AppointmentFactory.create()  # somebody else's
    body = staff_client.get(f"{BASE}customers/{customer.pk}/appointments/").json()
    assert [row["id"] for row in body["results"]] == [rows[1].pk, rows[2].pk, rows[0].pk]
    first = body["results"][0]
    assert set(first) == {"id", "start", "end", "status", "specialist", "service", "location", "price"}
    assert first["specialist"] == {"id": rows[1].professional_id, "name": rows[1].professional.name}
    assert first["service"] == {"id": rows[1].service_id, "name": rows[1].service.name_uz}
    assert first["location"] == {"id": rows[1].location_id, "name": rows[1].location.name_uz}
    assert (first["price"], first["status"]) == (150_000, "requested")
    assert body["page_size"] == 20
    paged = staff_client.get(f"{BASE}customers/{customer.pk}/appointments/", {"page_size": 50}).json()
    assert paged["page_size"] == 50
    assert (
        staff_client.get(f"{BASE}customers/{customer.pk}/appointments/", {"page_size": 7}).status_code == 400
    )


def test_the_appointment_history_of_an_unknown_customer_is_404(staff_client: APIClient) -> None:
    assert staff_client.get(f"{BASE}customers/999999/appointments/").status_code == 404


# --- notes -----------------------------------------------------------------------------------------


def test_add_and_list_notes_newest_first(staff_client: APIClient, staff: StaffUser) -> None:
    customer = CustomerFactory.create()
    created = staff_client.post(f"{BASE}customers/{customer.pk}/notes/", {"body": "  Birinchi izoh  "})
    assert created.status_code == 201, created.json()
    note = created.json()
    assert note["body"] == "Birinchi izoh"
    assert note["author"] == {"id": staff.pk, "display_name": staff.full_name}
    assert note["can_edit"] is True
    second = staff_client.post(f"{BASE}customers/{customer.pk}/notes/", {"body": "Ikkinchi"}).json()
    listing = staff_client.get(f"{BASE}customers/{customer.pk}/notes/").json()
    assert [row["id"] for row in listing["results"]] == [second["id"], note["id"]]
    assert listing["page_size"] == 20
    assert actions() == ["customer.note_added", "customer.note_added"]
    entry = AuditEntry.objects.first()
    assert entry is not None
    assert entry.entity_id == str(customer.pk)
    assert "Birinchi" not in str(entry.after)  # the text is never audited


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({}, ("body", "required")),
        ({"body": ""}, ("body", "blank")),
        ({"body": "   "}, ("body", "blank")),
        ({"body": "x" * 2001}, ("body", "max_length")),
    ],
)
def test_note_validation(staff_client: APIClient, body: dict[str, Any], expected: tuple[str, str]) -> None:
    customer = CustomerFactory.create()
    response = staff_client.post(f"{BASE}customers/{customer.pk}/notes/", body)
    assert response.status_code == 400
    assert codes(response) == [expected]
    assert not CustomerNote.objects.exists()


def test_a_note_of_2000_characters_is_accepted(staff_client: APIClient) -> None:
    customer = CustomerFactory.create()
    assert staff_client.post(f"{BASE}customers/{customer.pk}/notes/", {"body": "x" * 2000}).status_code == 201


def test_notes_of_an_unknown_customer_are_404(staff_client: APIClient) -> None:
    assert staff_client.get(f"{BASE}customers/999999/notes/").status_code == 404
    assert staff_client.post(f"{BASE}customers/999999/notes/", {"body": "x"}).status_code == 404


def test_the_author_edits_and_deletes_their_own_note(staff_client: APIClient, staff: StaffUser) -> None:
    note = CustomerNoteFactory.create(author=staff, body="Eski")
    url = f"{BASE}customers/{note.customer_id}/notes/{note.pk}/"
    patched = staff_client.patch(url, {"body": "Yangi"})
    assert patched.status_code == 200, patched.json()
    assert patched.json()["body"] == "Yangi"
    note.refresh_from_db()
    assert note.body == "Yangi"
    assert staff_client.delete(url).status_code == 204
    assert not CustomerNote.objects.exists()
    assert actions() == ["customer.note_updated", "customer.note_deleted"]


def test_another_staff_member_gets_403_and_nothing_changes() -> None:
    note = CustomerNoteFactory.create(body="Meniki")
    other = client_for(StaffUserFactory.create())
    url = f"{BASE}customers/{note.customer_id}/notes/{note.pk}/"
    assert other.patch(url, {"body": "Boshqacha"}).status_code == 403
    assert other.delete(url).status_code == 403
    note.refresh_from_db()
    assert note.body == "Meniki"
    listed = other.get(f"{BASE}customers/{note.customer_id}/notes/").json()["results"]
    assert listed[0]["can_edit"] is False
    assert actions() == []


@pytest.mark.parametrize("flag", ["is_manager", "is_superuser"])
def test_managers_and_superusers_manage_any_note(flag: str) -> None:
    note = CustomerNoteFactory.create()
    boss = client_for(StaffUserFactory.create(**{flag: True}))
    url = f"{BASE}customers/{note.customer_id}/notes/{note.pk}/"
    assert boss.get(f"{BASE}customers/{note.customer_id}/notes/").json()["results"][0]["can_edit"] is True
    assert boss.patch(url, {"body": "Tuzatildi"}).status_code == 200
    assert boss.delete(url).status_code == 204


def test_a_note_of_another_customer_or_a_missing_one_is_404(
    staff_client: APIClient, staff: StaffUser
) -> None:
    note = CustomerNoteFactory.create(author=staff)
    other = CustomerFactory.create()
    assert (
        staff_client.patch(f"{BASE}customers/{other.pk}/notes/{note.pk}/", {"body": "x"}).status_code == 404
    )
    assert staff_client.delete(f"{BASE}customers/{note.customer_id}/notes/999999/").status_code == 404


def test_a_note_outlives_its_deleted_author(staff_client: APIClient) -> None:
    author = StaffUserFactory.create()
    note = CustomerNoteFactory.create(author=author)
    author.delete()
    body = staff_client.get(f"{BASE}customers/{note.customer_id}/notes/").json()
    assert body["results"][0]["author"] is None
    assert body["results"][0]["can_edit"] is False


def test_notes_page_sizes(staff_client: APIClient) -> None:
    customer = CustomerFactory.create()
    CustomerNoteFactory.create_batch(3, customer=customer)
    assert (
        staff_client.get(f"{BASE}customers/{customer.pk}/notes/", {"page_size": 50}).json()["page_size"] == 50
    )
    assert staff_client.get(f"{BASE}customers/{customer.pk}/notes/", {"page_size": 100}).status_code == 400


# --- tags: the list --------------------------------------------------------------------------------


def test_create_list_patch_and_delete_tags(staff_client: APIClient) -> None:
    created = staff_client.post(
        f"{BASE}customer-tags/", {"slug": "vip", "name": {"uz": "VIP mijoz", "ru": "ВИП"}, "color": "gold"}
    )
    assert created.status_code == 201, created.json()
    tag = created.json()
    assert tag == {
        "id": tag["id"],
        "slug": "vip",
        "name": {"uz": "VIP mijoz", "ru": "ВИП", "en": ""},
        "color": "gold",
        "position": 0,
    }
    second = staff_client.post(
        f"{BASE}customer-tags/", {"slug": "allergiya", "name": {"uz": "Allergiya"}}
    ).json()
    assert (second["color"], second["position"]) == ("gray", 1)
    listing = staff_client.get(f"{BASE}customer-tags/").json()
    assert [row["slug"] for row in listing["results"]] == ["vip", "allergiya"]
    patched = staff_client.patch(
        f"{BASE}customer-tags/{tag['id']}/", {"name": {"en": "VIP"}, "color": "purple"}
    ).json()
    assert patched["name"] == {"uz": "VIP mijoz", "ru": "ВИП", "en": "VIP"}
    assert patched["color"] == "purple"
    assert staff_client.delete(f"{BASE}customer-tags/{tag['id']}/").status_code == 204
    assert [row["slug"] for row in staff_client.get(f"{BASE}customer-tags/").json()["results"]] == [
        "allergiya"
    ]
    assert CustomerTag.objects.get().position == 0  # positions are compacted
    assert actions() == [
        "customer_tag.created",
        "customer_tag.created",
        "customer_tag.updated",
        "customer_tag.deleted",
    ]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"name": {"uz": "Yaxshi"}}, ("slug", "required")),
        ({"slug": "A", "name": {"uz": "Yaxshi"}}, ("slug", "invalid")),
        ({"slug": "order", "name": {"uz": "Yaxshi"}}, ("slug", "invalid")),
        ({"slug": "ok-slug"}, ("name", "required")),
        ({"slug": "ok-slug", "name": {"uz": "Y"}}, ("name.uz", "min_length")),
        ({"slug": "ok-slug", "name": {"uz": "x" * 41}}, ("name.uz", "max_length")),
        ({"slug": "ok-slug", "name": {"uz": "Yaxshi"}, "color": "pink"}, ("color", "invalid_choice")),
    ],
)
def test_tag_validation(staff_client: APIClient, body: dict[str, Any], expected: tuple[str, str]) -> None:
    response = staff_client.post(f"{BASE}customer-tags/", body)
    assert response.status_code == 400, response.json()
    assert codes(response) == [expected]


def test_a_taken_slug_is_400_unique_and_the_slug_never_changes(staff_client: APIClient) -> None:
    tag = CustomerTagFactory.create(slug="vip")
    taken = staff_client.post(f"{BASE}customer-tags/", {"slug": "vip", "name": {"uz": "Boshqa"}})
    assert taken.status_code == 400
    assert codes(taken) == [("slug", "unique")]
    renamed = staff_client.patch(f"{BASE}customer-tags/{tag.pk}/", {"slug": "other"})
    assert renamed.status_code == 400
    assert codes(renamed) == [("slug", "read_only")]
    assert staff_client.patch(f"{BASE}customer-tags/999999/", {"color": "red"}).status_code == 404
    assert staff_client.delete(f"{BASE}customer-tags/999999/").status_code == 404


def test_reorder_tags(staff_client: APIClient) -> None:
    CustomerTagFactory.create(slug="aa", position=0)
    CustomerTagFactory.create(slug="bb", position=1)
    CustomerTagFactory.create(slug="cc", position=2)
    ok = staff_client.put(f"{BASE}customer-tags/order/", {"slugs": ["cc", "aa", "bb"]})
    assert ok.status_code == 200, ok.json()
    assert [row["slug"] for row in ok.json()["results"]] == ["cc", "aa", "bb"]
    assert [row["position"] for row in ok.json()["results"]] == [0, 1, 2]
    for bad in (["aa", "bb"], ["aa", "bb", "bb"], ["aa", "bb", "cc", "dd"]):
        response = staff_client.put(f"{BASE}customer-tags/order/", {"slugs": bad})
        assert response.status_code == 400
        assert codes(response) == [("slugs", "mismatch")]
    assert actions() == ["customer_tag.reordered"]


def test_deleting_a_tag_detaches_it(staff_client: APIClient) -> None:
    link = CustomerTagLinkFactory.create()
    keep = CustomerTagLinkFactory.create(customer=link.customer)
    assert staff_client.delete(f"{BASE}customer-tags/{link.tag_id}/").status_code == 204
    assert list(CustomerTagLink.objects.values_list("pk", flat=True)) == [keep.pk]
    entry = AuditEntry.objects.get(action="customer_tag.deleted")
    assert entry.before is not None
    assert entry.before["detached_customers"] == 1


# --- tags: on a customer ---------------------------------------------------------------------------


def test_put_customer_tags_replaces_the_set(staff_client: APIClient) -> None:
    customer = CustomerFactory.create()
    vip, allergy, loyal = (CustomerTagFactory.create(position=n) for n in range(3))
    url = f"{BASE}customers/{customer.pk}/tags/"
    first = staff_client.put(url, {"tag_ids": [loyal.pk, vip.pk, vip.pk]})
    assert first.status_code == 200, first.json()
    assert [row["slug"] for row in first.json()["results"]] == [vip.slug, loyal.slug]  # display order
    second = staff_client.put(url, {"tag_ids": [allergy.pk, vip.pk]}).json()
    assert [row["id"] for row in second["results"]] == [vip.pk, allergy.pk]
    assert staff_client.put(url, {"tag_ids": []}).json() == {"results": []}
    assert not CustomerTagLink.objects.filter(customer=customer).exists()
    assert staff_client.put(url, {"tag_ids": []}).status_code == 200  # no change: no audit row
    assert actions() == ["customer.tags_set"] * 3
    last = AuditEntry.objects.order_by("-id").first()
    assert last is not None
    assert last.before == {"tags": sorted([vip.slug, allergy.slug])}


def test_put_customer_tags_validation(staff_client: APIClient) -> None:
    customer = CustomerFactory.create()
    tag = CustomerTagFactory.create()
    url = f"{BASE}customers/{customer.pk}/tags/"
    unknown = staff_client.put(url, {"tag_ids": [tag.pk, 999999]})
    assert unknown.status_code == 400
    assert codes(unknown) == [("tag_ids", "does_not_exist")]
    assert codes(staff_client.put(url, {})) == [("tag_ids", "required")]
    assert codes(staff_client.put(url, {"tag_ids": ["x"]})) == [("tag_ids.0", "invalid")]
    assert codes(staff_client.put(url, {"tag_ids": list(range(1, 22))})) == [("tag_ids", "max_items")]
    assert not CustomerTagLink.objects.exists()
    assert staff_client.put(f"{BASE}customers/999999/tags/", {"tag_ids": []}).status_code == 404


def test_twenty_tags_are_accepted(staff_client: APIClient) -> None:
    customer = CustomerFactory.create()
    tags = [CustomerTagFactory.create() for _ in range(20)]
    response = staff_client.put(f"{BASE}customers/{customer.pk}/tags/", {"tag_ids": [t.pk for t in tags]})
    assert response.status_code == 200
    assert len(response.json()["results"]) == 20


def test_the_card_carries_the_tags_and_the_list_filters_by_tag(staff_client: APIClient) -> None:
    tagged, other = CustomerFactory.create(), CustomerFactory.create()
    vip = CustomerTagFactory.create(slug="vip", color=enums.CustomerTagColor.GOLD, name_uz="VIP")
    CustomerTagLinkFactory.create(customer=tagged, tag=vip)
    card = staff_client.get(f"{BASE}customers/{tagged.pk}/").json()
    assert card["tags"] == [
        {
            "id": vip.pk,
            "slug": "vip",
            "name": {"uz": "VIP", "ru": "", "en": ""},
            "color": "gold",
            "position": vip.position,
        }
    ]
    assert staff_client.get(f"{BASE}customers/{other.pk}/").json()["tags"] == []
    listed = staff_client.get(f"{BASE}customers/", {"tag": "vip"}).json()
    assert [row["id"] for row in listed["results"]] == [tagged.pk]
    assert staff_client.get(f"{BASE}customers/", {"tag": "nobody"}).json()["results"] == []
    export = staff_client.get(f"{BASE}customers/", {"tag": "vip", "export": "csv"})
    assert export.status_code == 200


def test_tag_services_directly() -> None:
    customer = CustomerFactory.create()
    actor = StaffUserFactory.create()
    tag = services.create_tag("vip", {"uz": "VIP"}, "gold", actor=actor)
    assert services.set_customer_tags(customer.pk, [tag.pk], actor=actor) == [tag]


# --- audit tiers, purge and seeds --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "entity"),
    [
        ("customer.note_added", "customer"),
        ("customer.note_updated", "customer"),
        ("customer.note_deleted", "customer"),
        ("customer.tags_set", "customer"),
        ("customer_tag.created", "customer_tag"),
        ("customer_tag.reordered", "customer_tag"),
    ],
)
def test_the_new_actions_are_business_tier(action: str, entity: str) -> None:
    assert audit_scopes.scope_of(action, "staff", entity) == audit_scopes.BUSINESS


def test_a_purge_deletes_notes_and_links_but_keeps_the_tags() -> None:
    customer = CustomerFactory.create()
    other = CustomerFactory.create()
    tag = CustomerTagFactory.create()
    CustomerTagLinkFactory.create(customer=customer, tag=tag)
    CustomerTagLinkFactory.create(customer=other, tag=tag)
    CustomerNoteFactory.create(customer=customer)
    kept = CustomerNoteFactory.create(customer=other)
    services.purge_customer(customer.pk)
    assert not CustomerNote.objects.filter(customer_id=customer.pk).exists()
    assert not CustomerTagLink.objects.filter(customer_id=customer.pk).exists()
    assert list(CustomerNote.objects.values_list("pk", flat=True)) == [kept.pk]
    assert CustomerTagLink.objects.filter(customer=other, tag=tag).exists()
    assert CustomerTag.objects.filter(pk=tag.pk).exists()


def test_the_demo_seed_adds_tags_and_notes_idempotently() -> None:
    from glowderma.accounts.seeds import MALIKA_ID
    from glowderma.core.seeding import SeedContext
    from glowderma.customers.seeds import seed_wishlist

    CustomerFactory.create(pk=MALIKA_ID)
    ctx = SeedContext(anchor=timeutils.now(), keep_open=False)
    seed_wishlist(ctx)
    seed_wishlist(ctx)
    assert CustomerTag.objects.count() == 4
    assert CustomerNote.objects.filter(customer_id=MALIKA_ID).count() == 2
    assert CustomerTagLink.objects.filter(customer_id=MALIKA_ID).count() == 2
