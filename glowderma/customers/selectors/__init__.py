"""Read side of `customers` (contract §2.6, design 03 §6.3): the admin customers list and the customer card.

`customers` owns no tables (decision T2): it sits above `loyalty`, `commerce`, `appointments` and
`notifications` and aggregates them. Every loyalty number comes from ``loyalty.selectors``: the list orders
by the SQL annotations of :func:`loyalty.selectors.list_annotations` (so sorting and paging happen in the
database), the card reads ``customer_totals`` / ``account_summary`` / ``tier_for`` / ``ledger_for_customer`` /
``purchases_for_customer``; the list's segment filter reuses ``notifications.selectors.segment_member_ids``,
the card's groups evaluate the same membership rule in one query (:func:`customer_groups`), and the upcoming
appointments come from ``appointments.selectors.upcoming_count``.

Three reads have no selector in their owning module yet and are implemented here against the models
(reported to the lead): the customer row itself (``accounts`` has no selectors module), the active device
(design 01 §1.2 ``accounts.selectors.primary_device``) and the newest order of a customer (``commerce`` has no
selectors module yet).

The customer API reads (customer contract §2.2, §2.3) live beside them: ``account`` (activity, the profile
and addresses) and ``catalog`` (categories, banners, products, the landing). ``landing`` holds the landing's
automatic rules and its hand-picked sections, which ``catalog.home`` and the admin «Bosh sahifa»
(``admin.home``) share. ``common`` holds the media and translation helpers. Callers import this facade.
"""

from glowderma.customers.selectors.account.activity import (
    is_dormant,
    last_activity_at,
)
from glowderma.customers.selectors.account.profile import (
    address_payload,
    customer_addresses,
    me_payload,
)
from glowderma.customers.selectors.admin.card import (
    CARD_DEVICES_LIMIT,
    DEVICE_COLUMNS,
    CustomerCard,
    CustomerOrders,
    DeviceInfo,
    Group,
    OnlineOrders,
    active_device,
    customer_card,
    customer_devices,
    customer_exists,
    customer_groups,
    customer_orders,
    get_customer,
    ledger_entry,
    newest_order,
)
from glowderma.customers.selectors.admin.crm import (
    customer_appointments,
    customer_notes,
    customer_tags,
    customer_tags_of,
    get_note,
    get_tag,
)
from glowderma.customers.selectors.admin.home import (
    home_section,
    home_sections,
)
from glowderma.customers.selectors.admin.listing import (
    DEFAULT_ORDERING,
    EMAIL_SEARCH_MIN_LENGTH,
    ORDERINGS,
    PHONE_SEARCH_MIN_DIGITS,
    SEARCH_MAX_LENGTH,
    customers_list,
    search_q,
)
from glowderma.customers.selectors.catalog.banners import (
    BANNER_LIMIT,
    banner_payload,
    customer_banners,
)
from glowderma.customers.selectors.catalog.categories import (
    active_category,
    active_category_count,
    category_payload,
    customer_categories,
)
from glowderma.customers.selectors.catalog.feed import (
    FEED_CURSOR_MAX_LENGTH,
    FEED_PAGE_SIZE,
    FeedCursor,
    FeedPage,
    decode_cursor,
    encode_cursor,
    product_feed,
)
from glowderma.customers.selectors.catalog.filters import (
    MAX_FACET_SLUGS,
    CatalogFilters,
    active_ids,
    apply_filters,
    facets,
)
from glowderma.customers.selectors.catalog.hero import (
    hero_slide,
    hero_slides,
)
from glowderma.customers.selectors.catalog.home import (
    RAIL_KEYS,
    cashback_payload,
    home_payload,
)
from glowderma.customers.selectors.catalog.products import (
    customer_products,
    filter_in_stock,
    main_images,
    order_customer_products,
    product_cards,
    product_detail,
    resolved_name_expression,
    visible_product_ids,
)
from glowderma.customers.selectors.catalog.suggest import (
    suggestions,
)
from glowderma.customers.selectors.catalog.wishlist import (
    WISHLIST_IDS_LIMIT,
    has_item,
    visible_items,
    wishlist_cards,
    wishlist_count,
    wishlist_ids,
)
from glowderma.customers.selectors.common import (
    NAME_COLLATION,
    localized_field,
    media_url,
    media_urls,
    product_name,
    seo_payload,
)
from glowderma.customers.selectors.landing.automatic import (
    BESTSELLERS_RAIL_MIN,
    LOW_STOCK_MAX,
    LOW_STOCK_MIN,
    RAIL_SIZE,
    SPOTLIGHT_SIZE,
)

__all__ = [
    "MAX_FACET_SLUGS",
    "CatalogFilters",
    "active_ids",
    "apply_filters",
    "facets",
    "main_images",
    "suggestions",
    "BANNER_LIMIT",
    "BESTSELLERS_RAIL_MIN",
    "CARD_DEVICES_LIMIT",
    "DEFAULT_ORDERING",
    "DEVICE_COLUMNS",
    "EMAIL_SEARCH_MIN_LENGTH",
    "FEED_CURSOR_MAX_LENGTH",
    "FEED_PAGE_SIZE",
    "LOW_STOCK_MAX",
    "LOW_STOCK_MIN",
    "NAME_COLLATION",
    "ORDERINGS",
    "PHONE_SEARCH_MIN_DIGITS",
    "RAIL_KEYS",
    "RAIL_SIZE",
    "SEARCH_MAX_LENGTH",
    "SPOTLIGHT_SIZE",
    "CustomerCard",
    "CustomerOrders",
    "DeviceInfo",
    "FeedCursor",
    "FeedPage",
    "Group",
    "OnlineOrders",
    "active_category",
    "active_category_count",
    "active_device",
    "address_payload",
    "banner_payload",
    "cashback_payload",
    "category_payload",
    "customer_addresses",
    "customer_appointments",
    "customer_notes",
    "customer_tags",
    "customer_tags_of",
    "get_note",
    "get_tag",
    "customer_banners",
    "customer_card",
    "customer_categories",
    "customer_devices",
    "customer_exists",
    "customer_groups",
    "customer_orders",
    "customer_products",
    "customers_list",
    "decode_cursor",
    "encode_cursor",
    "filter_in_stock",
    "get_customer",
    "hero_slide",
    "hero_slides",
    "home_payload",
    "home_section",
    "home_sections",
    "is_dormant",
    "last_activity_at",
    "ledger_entry",
    "localized_field",
    "me_payload",
    "media_url",
    "media_urls",
    "newest_order",
    "order_customer_products",
    "product_cards",
    "product_detail",
    "product_feed",
    "product_name",
    "resolved_name_expression",
    "search_q",
    "seo_payload",
    "visible_product_ids",
    "visible_items",
    "wishlist_cards",
    "wishlist_count",
    "wishlist_ids",
    "has_item",
    "WISHLIST_IDS_LIMIT",
]
