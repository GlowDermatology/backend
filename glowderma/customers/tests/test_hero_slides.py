"""The landing's hero slides (admin contract §2.22, customer ``GET home/`` ``hero``): staff make a slide for a
product, give it pictures and texts and publish it; the website shows the published copy inside its dates
while the product is visible, with the product's price and stock as they are now. An edit of a published
slide is not public until it is published again, and no stored picture a copy names is ever deleted."""

from __future__ import annotations

import uuid
from datetime import timedelta
from io import BytesIO
from typing import Any

import pytest
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.db import connection
from django.test.utils import CaptureQueriesContext
from PIL import Image
from rest_framework.test import APIClient

from glowderma.accounts.models import StaffUser
from glowderma.catalog import hero
from glowderma.catalog.models import HeroSlide, HeroSlideContent, Product
from glowderma.catalog.tests.factories import (
    CategoryFactory,
    ProductFactory,
    ProductImageFactory,
    ProductStockFactory,
)
from glowderma.catalog.tests.helpers import upload
from glowderma.commerce import selectors as commerce_selectors
from glowderma.core import enums, timeutils
from glowderma.core.media_storage import missing_names
from glowderma.core.models import AuditEntry
from glowderma.core.tests.storefront_support import revalidated
from glowderma.customers.tests.p1_support import app_client

pytestmark = pytest.mark.django_db
SLIDES = "/api/v1/admin/hero-slides/"
HOME = "/api/v1/home/"


@pytest.fixture(autouse=True)
def no_bestsellers() -> Any:
    cache.delete(commerce_selectors.BESTSELLERS_CACHE_KEY)
    yield
    cache.delete(commerce_selectors.BESTSELLERS_CACHE_KEY)


def product(**fields: Any) -> Product:
    row = ProductFactory.create(**fields)
    ProductStockFactory.create(product=row, quantity=7)
    ProductImageFactory.create(product=row)
    return row


def key() -> str:
    return str(uuid.uuid4())


def create(client: APIClient, row: Product, **body: Any) -> dict[str, Any]:
    response = client.post(SLIDES, {"product_id": row.pk, **body}, format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert response.status_code == 201, response.content
    created: dict[str, Any] = response.json()
    return created


def patch(client: APIClient, slide_id: int, **body: Any) -> Any:
    return client.patch(f"{SLIDES}{slide_id}/", body, format="json", HTTP_IDEMPOTENCY_KEY=key())


def picture(client: APIClient, slide_id: int, shape: str = "desktop", **form: Any) -> Any:
    size = form.pop("size", (1500, 1200) if shape == "desktop" else (800, 1000))
    body = {"shape": shape, "image": form.pop("image", None) or upload("JPEG", size=size), **form}
    return client.put(f"{SLIDES}{slide_id}/picture/", body, format="multipart", HTTP_IDEMPOTENCY_KEY=key())


def act(client: APIClient, slide_id: int, action: str) -> Any:
    return client.post(f"{SLIDES}{slide_id}/{action}/", format="json", HTTP_IDEMPOTENCY_KEY=key())


def published(client: APIClient, row: Product, headline: str = "Keracnyl Serum") -> dict[str, Any]:
    """A slide on the website: its picture, its headline, published."""
    slide = create(client, row)
    assert picture(client, slide["id"]).status_code == 200
    assert patch(client, slide["id"], headline={"uz": headline}).status_code == 200
    response = act(client, slide["id"], "publish")
    assert response.status_code == 200, response.content
    result: dict[str, Any] = response.json()
    return result


def home(lang: str = "uz") -> list[dict[str, Any]]:
    response = app_client().get(HOME, HTTP_ACCEPT_LANGUAGE=lang)
    assert response.status_code == 200, response.content
    slides: list[dict[str, Any]] = response.json()["hero"]
    return slides


def errors(response: Any) -> list[tuple[str | None, str]]:
    return [(error["field"], error["code"]) for error in response.json()["errors"]]


def stored(name: str) -> bool:
    return bool(default_storage.exists(name))


def test_a_new_slide_is_a_draft_that_the_website_does_not_show(
    staff_client: APIClient, staff: StaffUser
) -> None:
    row = product(name_uz="Keracnyl serum", price=265_000)
    slide = create(staff_client, row, layout="editorial_right", tone="ivory")
    assert slide["status"] == "draft" and slide["position"] == 0
    assert (slide["live"], slide["has_changes"], slide["showing"], slide["issue"]) == (
        None,
        False,
        False,
        None,
    )
    assert slide["draft"] == {
        "image_url": None,
        "image_width": None,
        "image_height": None,
        "image_mobile_url": None,
        "image_mobile_width": None,
        "image_mobile_height": None,
        "layout": "editorial_right",
        "tone": "ivory",
        "overlay": 70,
        "headline": {"uz": "", "ru": "", "en": ""},
        "subtitle": {"uz": "", "ru": "", "en": ""},
        "badge": {"uz": "", "ru": "", "en": ""},
        "benefits": [],
    }
    assert slide["product"]["id"] == row.pk and slide["product"]["visible"] is True
    assert slide["product"]["card"]["price"] == 265_000 and slide["product"]["card"]["available"] == 7
    assert slide["created_by"] == (staff.full_name or staff.email)
    assert AuditEntry.objects.filter(action="hero_slide.created", entity_id=str(slide["id"])).exists()
    assert home() == []
    # A second slide for the same product is allowed and goes last.
    assert create(staff_client, row)["position"] == 1
    listed = staff_client.get(SLIDES).json()["results"]
    assert [item["id"] for item in listed] == [slide["id"], slide["id"] + 1]


def test_editing_merges_text_leaves_replaces_benefits_and_checks_limits(staff_client: APIClient) -> None:
    slide = create(staff_client, product())
    first = patch(
        staff_client,
        slide["id"],
        headline={"uz": "  Keracnyl   Serum ", "ru": "Керакнил"},
        subtitle={"uz": "Muammoli teri uchun"},
        badge={"uz": "Yangi"},
        benefits=[
            {"icon": "droplet", "text": {"uz": "Yengil tekstura", "ru": "Лёгкая текстура"}},
            {"icon": "leaf", "text": {"ru": "без узбекского"}},
        ],
        overlay=40,
    )
    assert first.status_code == 200, first.content
    draft = first.json()["draft"]
    assert draft["headline"] == {"uz": "Keracnyl Serum", "ru": "Керакнил", "en": ""}
    # A benefit with no Uzbek text is dropped (the other languages fall back to it).
    assert draft["benefits"] == [
        {"icon": "droplet", "text": {"uz": "Yengil tekstura", "ru": "Лёгкая текстура", "en": ""}}
    ]
    assert draft["overlay"] == 40
    second = patch(staff_client, slide["id"], headline={"en": "Keracnyl Serum"}, benefits=[]).json()["draft"]
    assert second["headline"] == {"uz": "Keracnyl Serum", "ru": "Керакнил", "en": "Keracnyl Serum"}
    assert second["benefits"] == [] and second["subtitle"]["uz"] == "Muammoli teri uchun"

    icon = {"icon": "rocket", "text": {"uz": "x"}}
    four = [{"icon": "sun", "text": {"uz": f"afzallik {n}"}} for n in range(4)]
    for body, field in (
        ({"headline": {"uz": "x" * 61}}, "headline.uz"),
        ({"badge": {"ru": "x" * 25}}, "badge.ru"),
        ({"benefits": [icon]}, "benefits.0.icon"),
        ({"benefits": four}, "benefits"),
        ({"layout": "diagonal"}, "layout"),
        ({"tone": "neon"}, "tone"),
        ({"overlay": 101}, "overlay"),
        ({"product_id": 999_999}, "product_id"),
        ({"starts_at": "2026-11-01T10:00:00"}, "starts_at"),
    ):
        refused = patch(staff_client, slide["id"], **body)
        assert refused.status_code == 400, body
        assert errors(refused)[0][0] == field, refused.json()
    dates = patch(
        staff_client, slide["id"], starts_at="2026-11-10T00:00:00+05:00", ends_at="2026-11-09T00:00:00+05:00"
    )
    assert errors(dates) == [("ends_at", "invalid")]
    audits = AuditEntry.objects.filter(action="hero_slide.updated", entity_id=str(slide["id"])).order_by("id")
    assert [sorted(entry.after or {}) for entry in audits][1] == ["draft.benefits", "draft.headline_en"]


def test_a_picture_is_cut_to_its_shape_and_stored_as_webp(staff_client: APIClient) -> None:
    slide = create(staff_client, product())
    # Any photo: without a crop the middle 5:4 of it is kept.
    wide = picture(staff_client, slide["id"], size=(2400, 1200))
    assert wide.status_code == 200, wide.content
    draft = wide.json()["draft"]
    assert (draft["image_width"], draft["image_height"]) == (1500, 1200)
    content = HeroSlideContent.objects.get(slide_id=slide["id"], stage="draft")
    name = str(content.image.name)
    assert name.startswith(f"hero/{slide['id']}/") and name.endswith(".webp") and stored(name)
    with default_storage.open(name) as handle, Image.open(BytesIO(handle.read())) as image:
        assert image.format == "WEBP" and image.size == (1500, 1200)
    # A crop staff chose (shares of the photo), as multipart text.
    cropped = picture(staff_client, slide["id"], size=(2400, 1200), crop="[0.5, 0.2, 0.5, 0.8]")
    assert cropped.status_code == 200, cropped.content
    assert (cropped.json()["draft"]["image_width"], cropped.json()["draft"]["image_height"]) == (1200, 960)
    # The phone picture is 4:5 and capped at 1200 px wide.
    tall = picture(staff_client, slide["id"], "mobile", size=(2000, 2400))
    assert (tall.json()["draft"]["image_mobile_width"], tall.json()["draft"]["image_mobile_height"]) == (
        1200,
        1500,
    )

    assert errors(picture(staff_client, slide["id"], size=(900, 720))) == [("image", "crop_too_small")]
    assert errors(picture(staff_client, slide["id"], "mobile", size=(600, 750))) == [
        ("image", "crop_too_small")
    ]
    for crop in ("[0.6, 0, 0.5, 0.8]", "[0, 0, 1, 1]", "[0, 0, 0, 0]"):  # outside, another shape, empty
        assert errors(picture(staff_client, slide["id"], size=(2400, 1200), crop=crop)) == [
            ("crop", "invalid_crop")
        ]
    assert errors(picture(staff_client, slide["id"], crop="middle")) == [("crop", "invalid")]
    assert errors(picture(staff_client, slide["id"], image=upload(content=b"not an image"))) == [
        ("image", "unsupported_image")
    ]
    assert errors(picture(staff_client, slide["id"], "poster")) == [("shape", "invalid_choice")]
    missing = staff_client.put(f"{SLIDES}{slide['id']}/picture/", {"shape": "desktop"}, format="multipart")
    assert errors(missing) == [("image", "required")]


def test_publishing_needs_the_picture_and_the_uzbek_headline(staff_client: APIClient) -> None:
    slide = create(staff_client, product())
    refused = act(staff_client, slide["id"], "publish")
    assert refused.status_code == 400
    assert errors(refused) == [("image", "required"), ("headline.uz", "required")]
    assert picture(staff_client, slide["id"]).status_code == 200
    assert errors(act(staff_client, slide["id"], "publish")) == [("headline.uz", "required")]
    patch(staff_client, slide["id"], headline={"uz": "Keracnyl Serum"})
    done = act(staff_client, slide["id"], "publish").json()
    assert (done["status"], done["showing"], done["has_changes"]) == ("published", True, False)
    assert done["live"] == done["draft"] and done["published_at"] is not None


def test_the_website_shows_the_live_copy_with_the_product_as_it_is_now(staff_client: APIClient) -> None:
    category = CategoryFactory.create(name_uz="Serumlar", name_ru="Сыворотки")
    row = product(name_uz="Keracnyl serum", price=265_000, category=category)
    slide = create(staff_client, row, layout="clinical", tone="ivory")
    picture(staff_client, slide["id"])
    picture(staff_client, slide["id"], "mobile")
    patch(
        staff_client,
        slide["id"],
        headline={"uz": "Keracnyl Serum", "ru": "Керакнил Сыворотка"},
        subtitle={"uz": "Muammoli teri uchun kundalik parvarish"},
        badge={"uz": "Yangi", "ru": "Новинка"},
        benefits=[
            {"icon": "droplet", "text": {"uz": "Yengil tekstura", "ru": "Лёгкая текстура"}},
            {"icon": "shield", "text": {"uz": "Kundalik parvarish"}},
        ],
        overlay=55,
    )
    act(staff_client, slide["id"], "publish")
    live = HeroSlideContent.objects.get(slide_id=slide["id"], stage="live")

    [shown] = home("ru")
    assert shown == {
        "id": slide["id"],
        "image_url": shown["image_url"],
        "image_width": 1500,
        "image_height": 1200,
        "image_mobile_url": shown["image_mobile_url"],
        "image_mobile_width": 800,
        "image_mobile_height": 1000,
        "layout": "clinical",
        "tone": "ivory",
        "overlay": 55,
        "badge": "Новинка",
        "headline": "Керакнил Сыворотка",
        "subtitle": "Muammoli teri uchun kundalik parvarish",  # no Russian: the Uzbek one
        "benefits": [
            {"icon": "droplet", "text": "Лёгкая текстура"},
            {"icon": "shield", "text": "Kundalik parvarish"},
        ],
        "product": shown["product"],
    }
    assert shown["image_url"].endswith(str(live.image.name))
    assert shown["image_mobile_url"].endswith(str(live.image_mobile.name))
    assert shown["product"]["id"] == row.pk and shown["product"]["price"] == 265_000
    assert shown["product"]["category"] == {"slug": category.slug, "name": "Сыворотки"}
    assert home("en")[0]["headline"] == "Keracnyl Serum"

    # The price is the product's, read when the page is built: nothing of it is stored on the slide.
    Product.objects.filter(pk=row.pk).update(price=199_000)
    assert home()[0]["product"]["price"] == 199_000


def test_an_edit_of_a_published_slide_is_not_public_until_it_is_published_again(
    staff_client: APIClient, django_capture_on_commit_callbacks: Any
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        slide = published(staff_client, product(), "Birinchi sarlavha")
    first = str(HeroSlideContent.objects.get(slide_id=slide["id"], stage="live").image.name)

    with django_capture_on_commit_callbacks(execute=True):
        edited = patch(staff_client, slide["id"], headline={"uz": "Ikkinchi sarlavha"}, tone="ivory").json()
        picture(staff_client, slide["id"], size=(2000, 1600))
    assert edited["has_changes"] is True and edited["live"]["headline"]["uz"] == "Birinchi sarlavha"
    second = str(HeroSlideContent.objects.get(slide_id=slide["id"], stage="draft").image.name)
    assert second != first and stored(first) and stored(second)  # the live copy still names the first
    assert [(s["headline"], s["tone"], s["image_width"]) for s in home()] == [
        ("Birinchi sarlavha", "espresso", 1500)
    ]
    assert missing_names(default_storage) == []

    # «Discard»: the draft is the live copy again and the unused picture goes.
    with django_capture_on_commit_callbacks(execute=True):
        discarded = act(staff_client, slide["id"], "discard").json()
    assert discarded["has_changes"] is False and discarded["draft"]["headline"]["uz"] == "Birinchi sarlavha"
    assert stored(first) and not stored(second)

    # Edit and publish: the website changes and the picture nothing names any more goes.
    with django_capture_on_commit_callbacks(execute=True):
        patch(staff_client, slide["id"], headline={"uz": "Uchinchi sarlavha"})
        picture(staff_client, slide["id"], size=(2000, 1600))
        again = act(staff_client, slide["id"], "publish").json()
    assert again["has_changes"] is False
    assert [(s["headline"], s["image_width"]) for s in home()] == [("Uchinchi sarlavha", 2000)]
    assert not stored(first) and missing_names(default_storage) == []
    assert AuditEntry.objects.filter(action="hero_slide.published", entity_id=str(slide["id"])).count() == 2


def test_removing_a_draft_picture_keeps_the_live_one(
    staff_client: APIClient, django_capture_on_commit_callbacks: Any
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        slide = published(staff_client, product())
        picture(staff_client, slide["id"], "mobile")
        act(staff_client, slide["id"], "publish")
        removed = staff_client.delete(
            f"{SLIDES}{slide['id']}/picture/?shape=mobile", HTTP_IDEMPOTENCY_KEY=key()
        )
    assert removed.status_code == 200, removed.content
    assert removed.json()["draft"]["image_mobile_url"] is None
    assert removed.json()["live"]["image_mobile_url"] is not None and removed.json()["has_changes"] is True
    live = HeroSlideContent.objects.get(slide_id=slide["id"], stage="live")
    assert stored(str(live.image_mobile.name)) and home()[0]["image_mobile_url"] is not None
    assert errors(staff_client.delete(f"{SLIDES}{slide['id']}/picture/", HTTP_IDEMPOTENCY_KEY=key())) == [
        ("shape", "required")
    ]


def test_unpublish_archive_restore_and_delete(
    staff_client: APIClient, django_capture_on_commit_callbacks: Any
) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        slide = published(staff_client, product())
    name = str(HeroSlideContent.objects.get(slide_id=slide["id"], stage="draft").image.name)
    assert (
        staff_client.delete(f"{SLIDES}{slide['id']}/", HTTP_IDEMPOTENCY_KEY=key()).json()["code"]
        == "hero_slide_published"
    )

    off = act(staff_client, slide["id"], "unpublish").json()
    assert (off["status"], off["live"], off["showing"]) == ("draft", None, False)
    assert off["draft"]["headline"]["uz"] == "Keracnyl Serum" and stored(name)  # the draft keeps everything
    assert home() == []
    for action in ("unpublish", "discard"):
        assert act(staff_client, slide["id"], action).json()["code"] == "hero_slide_not_published"

    archived = act(staff_client, slide["id"], "archive").json()
    assert archived["status"] == "archived"
    assert staff_client.get(SLIDES).json()["results"] == []
    assert [item["id"] for item in staff_client.get(f"{SLIDES}?archived=true").json()["results"]] == [
        slide["id"]
    ]
    assert act(staff_client, slide["id"], "publish").json()["code"] == "hero_slide_archived"
    assert act(staff_client, slide["id"], "restore").json()["status"] == "draft"
    assert act(staff_client, slide["id"], "publish").json()["status"] == "published"
    assert act(staff_client, slide["id"], "explode").status_code == 404

    with django_capture_on_commit_callbacks(execute=True):
        act(staff_client, slide["id"], "archive")
        assert staff_client.delete(f"{SLIDES}{slide['id']}/", HTTP_IDEMPOTENCY_KEY=key()).status_code == 204
    assert not HeroSlide.objects.exists() and not HeroSlideContent.objects.exists() and not stored(name)
    assert AuditEntry.objects.filter(action="hero_slide.deleted", entity_id=str(slide["id"])).exists()
    assert staff_client.get(f"{SLIDES}{slide['id']}/").status_code == 404


def test_a_slide_shows_inside_its_dates_while_its_product_is_visible(staff_client: APIClient) -> None:
    later = published(staff_client, product(), "Keyinroq")
    ended = published(staff_client, product(), "Tugagan")
    hidden_product = product()
    hidden = published(staff_client, hidden_product, "Yashirin")
    now = published(staff_client, product(), "Hozir")
    instant = timeutils.now()
    hour, day = timedelta(hours=1), timedelta(days=1)
    patch(staff_client, later["id"], starts_at=(instant + hour).isoformat())
    patch(
        staff_client,
        ended["id"],
        starts_at=(instant - 2 * day).isoformat(),
        ends_at=(instant - hour).isoformat(),
    )
    patch(
        staff_client, now["id"], starts_at=(instant - hour).isoformat(), ends_at=(instant + hour).isoformat()
    )
    Product.objects.filter(pk=hidden_product.pk).update(status=enums.ProductStatus.HIDDEN)

    assert [slide["headline"] for slide in home()] == ["Hozir"]
    listed = {
        item["id"]: (item["showing"], item["issue"]) for item in staff_client.get(SLIDES).json()["results"]
    }
    assert listed == {
        later["id"]: (False, "scheduled"),
        ended["id"]: (False, "ended"),
        hidden["id"]: (False, "product_hidden"),
        now["id"]: (True, None),
    }
    card = staff_client.get(f"{SLIDES}{hidden['id']}/").json()["product"]
    assert (card["visible"], card["card"]) == (False, None) and card["image_url"] is not None
    # Clearing a date applies at once.
    patch(staff_client, later["id"], starts_at=None)
    assert [slide["headline"] for slide in home()] == ["Keyinroq", "Hozir"]


def test_the_order_is_the_carousels_and_at_most_eight_show(staff_client: APIClient) -> None:
    rows = [published(staff_client, product(), f"Slayd {n}") for n in range(9)]
    ids = [row["id"] for row in rows]
    assert [slide["id"] for slide in home()] == ids[:8]
    order = [ids[8], *ids[:8]]
    moved = staff_client.put(f"{SLIDES}order/", {"ids": order}, format="json", HTTP_IDEMPOTENCY_KEY=key())
    assert moved.status_code == 200, moved.content
    assert [item["id"] for item in moved.json()["results"]] == order
    assert [slide["id"] for slide in home()] == order[:8]
    for wrong in (ids[:8], [*ids, ids[0]], [*ids[:8], 999_999]):
        refused = staff_client.put(
            f"{SLIDES}order/", {"ids": wrong}, format="json", HTTP_IDEMPOTENCY_KEY=key()
        )
        assert errors(refused) == [("ids", "mismatch")]
    assert AuditEntry.objects.filter(action="hero_slide.reordered").count() == 1


def test_the_landing_reads_slides_in_a_bounded_number_of_queries(staff_client: APIClient) -> None:
    def cost() -> int:
        with CaptureQueriesContext(connection) as captured:
            assert app_client().get(HOME).status_code == 200
        return len(captured.captured_queries)

    published(staff_client, product())
    one = cost()
    for n in range(5):
        published(staff_client, product(), f"Slayd {n}")
    assert cost() == one


def test_every_public_change_marks_the_landing_stale(
    staff_client: APIClient, staff: StaffUser, django_capture_on_commit_callbacks: Any
) -> None:
    capture = django_capture_on_commit_callbacks
    slide = published(staff_client, product())
    slide_id = slide["id"]
    home_tag = {"shop:home"}
    assert revalidated(capture, lambda: hero.unpublish(slide_id, actor=staff)) == home_tag
    assert revalidated(capture, lambda: hero.publish(slide_id, actor=staff)) == home_tag
    assert revalidated(capture, lambda: hero.reorder([slide_id], actor=staff)) == set()  # nothing moved
    data = hero.SlideInput(ends_at=timeutils.now() + timedelta(days=1), ends_at_set=True)
    assert revalidated(capture, lambda: hero.update_slide(slide_id, data, actor=staff)) == home_tag
    assert revalidated(capture, lambda: hero.archive(slide_id, actor=staff)) == home_tag


def test_only_staff(anon_client: APIClient) -> None:
    for method, path in (
        ("get", SLIDES),
        ("post", SLIDES),
        ("put", f"{SLIDES}order/"),
        ("get", f"{SLIDES}1/"),
        ("patch", f"{SLIDES}1/"),
        ("delete", f"{SLIDES}1/"),
        ("post", f"{SLIDES}1/publish/"),
        ("put", f"{SLIDES}1/picture/"),
        ("delete", f"{SLIDES}1/picture/?shape=mobile"),
    ):
        assert getattr(anon_client, method)(path).status_code == 401, (method, path)
