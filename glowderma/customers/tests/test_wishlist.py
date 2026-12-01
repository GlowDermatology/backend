"""The wishlist (customer contract §2.16): ``me/wishlist/``, ``me/wishlist/ids/``, ``me/wishlist/{id}/``."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import IntegrityError, connection, transaction
from django.test import override_settings

from glowderma.accounts.models import Customer
from glowderma.accounts.tests.factories import CustomerFactory
from glowderma.catalog.models import Product
from glowderma.catalog.tests.factories import CategoryFactory, ProductFactory
from glowderma.core import enums, timeutils
from glowderma.customers.models import WishlistItem
from glowderma.customers.selectors.catalog import wishlist
from glowderma.customers.tests.factories import WishlistItemFactory
from glowderma.customers.tests.p1_support import PASSWORD, Signed, app_client, password_customer

pytestmark = pytest.mark.django_db
WISHLIST = "/api/v1/me/wishlist/"
IDS = WISHLIST + "ids/"


@pytest.fixture
def signed() -> Signed:
    return Signed(CustomerFactory.create())


def save(signed: Signed, product: Product, *, age: int = 0) -> WishlistItem:
    item = WishlistItemFactory.create(customer=signed.customer, product=product)
    WishlistItem.objects.filter(pk=item.pk).update(created_at=timeutils.now() - timedelta(minutes=age))
    return item


def result_ids(response: Any) -> list[int]:
    return [row["id"] for row in response.data["results"]]


def test_unique_per_customer_and_product(signed: Signed) -> None:
    product = ProductFactory.create()
    WishlistItemFactory.create(customer=signed.customer, product=product)
    with pytest.raises(IntegrityError), transaction.atomic():
        WishlistItemFactory.create(customer=signed.customer, product=product)
    WishlistItemFactory.create(customer=CustomerFactory.create(), product=product)  # another customer: fine


def test_recent_index_exists() -> None:
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, WishlistItem._meta.db_table)
    assert "customers_wishlist_recent" in constraints
    assert constraints["customers_wishlist_recent"]["orders"] == ["ASC", "DESC"]


@pytest.mark.django_db(transaction=True)
def test_customers_migrations_reverse_to_zero_and_forward_again() -> None:
    call_command("migrate", "customers", "zero", verbosity=0)
    assert WishlistItem._meta.db_table not in connection.introspection.table_names()
    call_command(
        "migrate", verbosity=0
    )  # the plain forward step: the app-scoped one leaves dependents behind
    assert WishlistItem._meta.db_table in connection.introspection.table_names()


@pytest.mark.parametrize(("method", "path"), [("get", ""), ("get", "ids/"), ("put", "1/"), ("delete", "1/")])
def test_auth_is_required(method: str, path: str) -> None:
    response = getattr(app_client(), method)(WISHLIST + path)
    assert response.status_code == 401


def test_put_adds_with_201_then_200_and_is_private(signed: Signed) -> None:
    product = ProductFactory.create()
    first = signed.client.put(f"{WISHLIST}{product.pk}/")
    assert (first.status_code, first.data) == (201, {"product_id": product.pk})
    assert first["Cache-Control"] == "private, no-store"
    second = signed.client.put(f"{WISHLIST}{product.pk}/")
    assert second.status_code == 200
    assert WishlistItem.objects.filter(customer=signed.customer).count() == 1


def test_put_unknown_or_invisible_product_is_404(signed: Signed) -> None:
    hidden = ProductFactory.create(status=enums.ProductStatus.HIDDEN)
    cheap = ProductFactory.create(price=500)
    inactive = ProductFactory.create(category=CategoryFactory.create(is_active=False))
    for product_id in (hidden.pk, cheap.pk, inactive.pk, 99999999):
        response = signed.client.put(f"{WISHLIST}{product_id}/")
        assert (response.status_code, response.data["code"]) == (404, "not_found"), product_id
    assert not WishlistItem.objects.exists()


@override_settings(WISHLIST_MAX_ITEMS=2)
def test_the_cap_is_409_wishlist_full_but_an_existing_product_is_still_200(signed: Signed) -> None:
    products = ProductFactory.create_batch(3)
    for product in products[:2]:
        assert signed.client.put(f"{WISHLIST}{product.pk}/").status_code == 201
    full = signed.client.put(f"{WISHLIST}{products[2].pk}/")
    assert (full.status_code, full.data["code"]) == (409, "wishlist_full")
    assert full.data["details"] == {"limit": 2}
    assert signed.client.put(f"{WISHLIST}{products[0].pk}/").status_code == 200


def test_default_cap_is_200() -> None:
    assert settings.WISHLIST_MAX_ITEMS == 200


def test_delete_is_204_twice(signed: Signed) -> None:
    product = ProductFactory.create()
    save(signed, product)
    assert signed.client.delete(f"{WISHLIST}{product.pk}/").status_code == 204
    assert signed.client.delete(f"{WISHLIST}{product.pk}/").status_code == 204
    assert signed.client.delete(f"{WISHLIST}99999999/").status_code == 204
    assert not WishlistItem.objects.exists()


def test_one_customer_never_touches_anothers_rows(signed: Signed) -> None:
    other = Signed(CustomerFactory.create(), fid="fid-p1-device-0002")
    product = ProductFactory.create()
    save(other, product)
    assert signed.client.get(IDS).data == {"ids": []}
    assert signed.client.delete(f"{WISHLIST}{product.pk}/").status_code == 204
    assert WishlistItem.objects.filter(customer=other.customer).count() == 1


def test_list_is_newest_first_in_the_card_shape_and_skips_hidden_products(signed: Signed) -> None:
    old, new, hidden = ProductFactory.create(), ProductFactory.create(), ProductFactory.create()
    save(signed, old, age=30)
    save(signed, new, age=10)
    save(signed, hidden, age=5)
    Product.objects.filter(pk=hidden.pk).update(status=enums.ProductStatus.HIDDEN)
    response = signed.client.get(WISHLIST)
    assert response.status_code == 200
    assert response["Cache-Control"] == "private, no-store"
    assert result_ids(response) == [new.pk, old.pk]
    assert set(response.data) == {"count", "page", "page_size", "page_count", "results"}
    catalog_card = app_client().get(f"/api/v1/catalog/products/{new.pk}/").data
    card = response.data["results"][0]
    assert set(card) <= set(catalog_card) and "in_cart_quantity" in card and "short_description" not in card
    assert WishlistItem.objects.filter(customer=signed.customer).count() == 3  # the hidden row is kept
    Product.objects.filter(pk=hidden.pk).update(status=enums.ProductStatus.ACTIVE)
    assert result_ids(signed.client.get(WISHLIST)) == [hidden.pk, new.pk, old.pk]


def test_list_page_sizes(signed: Signed) -> None:
    for index, product in enumerate(ProductFactory.create_batch(3)):
        save(signed, product, age=index)
    assert signed.client.get(WISHLIST).data["page_size"] == 20
    assert signed.client.get(WISHLIST, {"page_size": 50}).data["page_size"] == 50
    assert signed.client.get(WISHLIST, {"page_size": 40}).status_code == 400


def test_ids_order_visibility_and_limit(signed: Signed, monkeypatch: pytest.MonkeyPatch) -> None:
    products = ProductFactory.create_batch(4)
    for index, product in enumerate(products):
        save(signed, product, age=40 - index)  # the last one is the newest
    Product.objects.filter(pk=products[1].pk).update(status=enums.ProductStatus.HIDDEN)
    response = signed.client.get(IDS)
    assert response.data == {"ids": [products[3].pk, products[2].pk, products[0].pk]}
    assert response["Cache-Control"] == "private, no-store"
    monkeypatch.setattr(wishlist, "WISHLIST_IDS_LIMIT", 2)
    assert signed.client.get(IDS).data == {"ids": [products[3].pk, products[2].pk]}


def test_the_ids_limit_is_500() -> None:
    assert wishlist.WISHLIST_IDS_LIMIT == 500


def test_wishlist_state_never_reaches_the_public_catalog(signed: Signed) -> None:
    product = ProductFactory.create()
    save(signed, product)
    for url in ("/api/v1/catalog/products/", f"/api/v1/catalog/products/{product.pk}/", "/api/v1/home/"):
        anonymous = app_client().get(url)
        authed = signed.client.get(url)
        assert "wishlist" not in anonymous.content.decode().lower(), url
        assert "wishlist" not in authed.content.decode().lower(), url
        assert anonymous["Cache-Control"].startswith("public"), url


def test_the_list_costs_a_bounded_number_of_queries(
    signed: Signed, django_assert_max_num_queries: Any
) -> None:
    for index, product in enumerate(ProductFactory.create_batch(8)):
        save(signed, product, age=index)
    with django_assert_max_num_queries(14):
        assert signed.client.get(WISHLIST).status_code == 200


def test_deleting_the_customer_removes_the_rows() -> None:
    customer = CustomerFactory.create()
    WishlistItemFactory.create(customer=customer)
    Customer.objects.filter(pk=customer.pk).delete()
    assert not WishlistItem.objects.exists()


def test_delete_me_clears_the_wishlist() -> None:
    signed = Signed(password_customer("+998907771777"))
    save(signed, ProductFactory.create())
    other = Signed(CustomerFactory.create(), fid="fid-p1-device-0003")
    save(other, ProductFactory.create())
    response = signed.client.delete("/api/v1/me/", {"password": PASSWORD})
    assert response.status_code == 204
    assert not WishlistItem.objects.filter(customer_id=signed.customer.pk).exists()
    assert WishlistItem.objects.filter(customer=other.customer).count() == 1
