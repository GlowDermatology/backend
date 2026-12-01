"""The admin lists accept ``page_size=100`` (additive) and still refuse everything outside their allow-list;
the exports ignore ``page_size`` altogether."""

import pytest
from rest_framework.test import APIClient

pytestmark = pytest.mark.django_db
BASE = "/api/v1/admin/"

# list path -> (accepted page sizes, default page size)
LISTS = {
    "orders/": ((6, 10, 25, 50, 100), 10),
    "products/": ((8, 20, 50, 100), 8),
    "customers/": ((20, 50, 100), 20),
    "payments/": ((20, 50, 100), 20),
    "audit-log/": ((20, 50, 100), 20),
}
CASES = [(path, size) for path, (sizes, _default) in LISTS.items() for size in sizes]


@pytest.mark.parametrize(("path", "size"), CASES)
def test_allowed_page_sizes(staff_client: APIClient, path: str, size: int) -> None:
    response = staff_client.get(BASE + path, {"page_size": size})
    assert response.status_code == 200, response.json()
    assert response.json()["page_size"] == size


@pytest.mark.parametrize("path", list(LISTS))
@pytest.mark.parametrize("size", ["7", "101", "0", "abc"])
def test_other_page_sizes_are_refused(staff_client: APIClient, path: str, size: str) -> None:
    response = staff_client.get(BASE + path, {"page_size": size})
    assert response.status_code == 400
    assert [(e["field"], e["code"]) for e in response.json()["errors"]] == [("page_size", "invalid_choice")]


@pytest.mark.parametrize("path", list(LISTS))
def test_default_page_size_is_unchanged(staff_client: APIClient, path: str) -> None:
    assert staff_client.get(BASE + path).json()["page_size"] == LISTS[path][1]


@pytest.mark.parametrize("path", ["orders/", "customers/", "payments/", "audit-log/", "products/"])
def test_exports_ignore_page_size(staff_client: APIClient, path: str) -> None:
    response = staff_client.get(BASE + path, {"export": "csv", "page_size": "100"})
    assert response.status_code == 200
    assert "csv" in response["Content-Type"]
