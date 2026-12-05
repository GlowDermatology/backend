from django.db.models import TextChoices
from drf_spectacular.plumbing import list_hash
from drf_spectacular.settings import spectacular_settings

from glowderma.core import enums

# Copied literally from docs/api/admin-api-v1.md section 3.1 (OrderEventType from section 4).
CONTRACT_TABLE: dict[str, list[str]] = {
    "OrderStatus": ["awaiting_payment", "processing", "handed_to_courier", "delivered", "cancelled"],
    "PaymentStatus": ["pending", "paid", "failed", "refunded"],
    "PaymentProvider": ["click", "payme", "uzum", "alifpay", "uzum_nasiya"],
    "FulfilmentMethod": ["delivery", "pickup"],
    "OrderChannel": ["ios", "android", "web"],
    "OrderPeriod": ["today", "week", "month", "all"],
    "EventSource": ["system", "bts", "admin", "yandex"],
    "OrderEventType": [
        "order_created",
        "reservation_created",
        "payment_confirmed",
        "billz_sale_recorded",
        "cashback_credited",
        "payment_failed",
        "shipment_created",
        "shipment_failed",
        "status_changed",
        "handed_to_courier",
        "delivered",
        "cancelled",
        "reservation_expired",
        "refund_requested",
        "refund_succeeded",
        "refund_failed",
        "delivery_failed",
        "shipment_returned",
    ],
    "CancellationReason": ["reservation_expired", "admin", "customer_request"],
    "ShipmentState": ["not_required", "not_created", "failed", "created"],
    "ShipmentVia": ["webhook", "polling"],
    "RefundState": ["requested", "submitting", "succeeded", "failed", "manual_required", "unknown"],
    "CashbackHoldState": ["active", "captured", "released"],
    "OrderCashbackKind": ["debit", "credit", "reversal"],
    "LedgerKind": ["credit", "debit", "adjustment", "reversal"],
    "LedgerSourceType": ["order", "billz_sale", "admin"],
    "AdjustmentDirection": ["add", "subtract"],
    "PurchaseSource": ["online", "store_qr"],
    "RateBasis": ["before_purchase", "with_purchase"],
    "PolicyVersionState": ["active", "scheduled", "expired", "superseded"],
    "TierWarning": ["gap", "uncovered_above"],
    "ProductStatus": ["active", "hidden"],
    "ProductChangeKind": [
        "created",
        "price_changed",
        "activated",
        "hidden",
        "promo_added",
        "promo_removed",
        "updated",
    ],
    "ProductOrdering": ["default", "name", "-name"],
    "ProductStockFilter": ["low", "out"],
    "ProductBulkAction": ["publish", "hide", "set_category", "set_promo", "clear_promo"],
    "ContentLanguage": ["uz", "ru", "en"],
    "CustomerStatus": ["active", "deleted"],
    "SpecialistRole": ["dermatologist", "cosmetologist"],
    "StaffRole": ["admin", "specialist"],
    "ServiceCategory": ["dermatology", "cosmetology"],
    "DirectoryOrdering": ["position", "name", "-name", "created_at", "-created_at"],
    # "cancelled" is the extra M2 literal (customers cancel their own appointments).
    "AppointmentStatus": ["requested", "confirmed", "rejected", "attended", "cancelled"],
    "AppointmentAction": ["confirm", "reject", "attend"],
    "RequestedVia": ["app", "admin"],
    "BlockKind": ["busy", "off"],
    "NotificationKind": ["promo", "general"],
    "NotificationState": [
        "draft",
        "tested",
        "scheduled",
        "sending",
        "stopping",
        "sent",
        "partially_sent",
        "cancelled",
        "failed",
    ],
    "AudienceType": ["all", "segment", "customer"],
    "LinkKind": ["none", "product", "url"],
    "BannerLinkKind": ["none", "product", "category", "url"],
    "TemplateStatus": ["processing", "handed_to_courier", "delivered", "cancelled"],
    "DashboardRange": ["today", "week", "month", "custom"],
    "DashboardBucket": ["hour", "day"],
    "JobKind": ["billz_import"],
    "JobState": ["queued", "running", "succeeded", "failed"],
    "BillzImportMode": ["delta", "full"],
    "SessionRevokeReason": [
        "logout",
        "expired",
        "password_changed",
        "deactivated",
        "replaced",
        "admin_revoked",
        "refresh_reused",  # M2 (customer contract §2.1.6, admin §3.1)
    ],
    "LogoutScope": ["current", "others", "all"],
    "ExportFormat": ["csv", "xlsx"],
    "IntegrationMode": ["fake", "live"],
    "SeoSeverity": ["error", "warning", "info"],
    "SeoIssueCode": [
        "name_missing",
        "name_translation_missing",
        "description_missing",
        "description_short",
        "images_missing",
        "alt_text_fallback",
        "category_missing",
        "seo_title_missing",
        "seo_title_short",
        "seo_title_long",
        "seo_description_missing",
        "seo_description_short",
        "seo_description_long",
        "image_missing",
        "no_active_products",
    ],
}
# Copied literally from docs/api/customer-api-v1.md section 3 (the enums marked new).
CUSTOMER_TABLE: dict[str, list[str]] = {
    "OtpPurpose": [
        "register",
        "login_new_device",
        "reset_password",
        "link_social",
        "verify_email",
        "attach_phone",
    ],
    "NextStep": ["verify_device", "verify_phone"],
    "CustomerSocialProvider": ["google", "facebook", "apple"],
    "SocialTokenType": ["id_token", "access_token"],
    "StockStatus": ["in_stock", "out_of_stock"],
    "CustomerProductOrdering": ["default", "price", "-price", "name"],
    "CartLineStatus": ["ok", "insufficient", "out_of_stock", "unavailable"],
    "OrderScope": ["active", "completed", "cancelled", "all"],
    "CustomerRefundState": ["in_progress", "completed"],
    "CashbackEarnedState": ["none", "credited", "reversed"],
    "TimelineType": [
        "order_created",
        "payment_confirmed",
        "payment_failed",
        "shipment_created",
        "handed_to_courier",
        "delivered",
        "cancelled",
        "refund_in_progress",
        "refund_succeeded",
        "delivery_failed",
        "shipment_returned",
    ],
    "ProgressStep": ["placed", "paid", "with_courier", "delivered", "picked_up", "cancelled"],
    "ProgressState": ["done", "current", "upcoming", "skipped"],
    "LedgerSource": ["online", "store", "admin"],
    "AppointmentScope": ["upcoming", "past"],
    "CalendarDayStatus": ["available", "full", "off"],
    "AppointmentCancelledBy": ["customer", "admin"],
    "InboxKind": ["promo", "general", "order_status", "appointment"],
    "InboxLinkKind": ["none", "product", "order", "appointment", "url"],
    "PushDataType": ["order_status", "appointment", "campaign", "account_security", "session_replaced"],
    "OtpChannel": ["sms", "email"],
    "AccountSecurityEvent": [
        "social_linked",
        "social_unlinked",
        "password_reset",
        "password_changed",
        "phone_attached",
        "email_attached",
    ],
}
# Yandex Delivery (plan §3.1; docs/integrations/yandex-delivery.md).
DELIVERY_TABLE: dict[str, list[str]] = {
    "DeliveryProvider": ["bts", "yandex"],
    "DeliveryMethod": ["standard", "express"],
    "ShipmentStage": [
        "awaiting_dispatch",
        "courier_requested",
        "courier_assigned",
        "courier_arrived",
        "in_transit",
        "at_destination",
        "delivered",
        "returning",
        "returned",
        "cancelled",
        "failed",
    ],
    "DeliveryIssueKind": [
        "dispatch_failed",
        "dispatch_unknown",
        "dispatch_review",
        "delivery_failed",
        "return_pending",
        "preparation_overdue",
        "cancel_incomplete",
        "parcel_unaccounted",
        "incident",
    ],
    "DeliveryIssueState": ["open", "resolved"],
    "DeliveryUnavailableReason": [
        "coordinates_required",
        "provider_unavailable",
        "out_of_zone",
        "method_disabled",
        "too_heavy",
        "warehouse_closed",
        "dispatch_suspended",
        "not_configured",
    ],
}
# Staff invite and forced password change (admin contract §2.1, §2.16; feat/admin-ux).
STAFF_TABLE: dict[str, list[str]] = {
    "StaffPasswordDelivery": ["temporary_password", "email_link", "both"],
    "StaffPasswordPurpose": ["invite", "reset"],
    "StaffInviteState": ["none", "pending", "expired", "used", "revoked"],
}
# Audit tiers and the appointments range (admin contract §2.13, §2.9; feat/admin-ux).
AUDIT_RANGE_TABLE: dict[str, list[str]] = {
    "AuditViewerTier": ["staff", "manager", "superuser"],
    "AppointmentRangeDetail": ["counts", "full"],
}
# AI product content assistant (admin contract §2.19, §3.1; feat/ai-assistant).
ASSISTANT_TABLE: dict[str, list[str]] = {
    "AssistantMode": ["fill_missing", "languages", "improve", "photos", "hero", "test"],
    "AssistantJobOutcome": ["pending", "applied", "partial", "discarded"],
    "AssistantImproveGoal": ["professional", "clear", "natural", "seo", "shorter"],
}
# The storefront landing page (``GET home/``; feat/live-landing).
HOME_TABLE: dict[str, list[str]] = {
    "HomeSpotlightReason": ["promo", "new", "bestseller", "low_stock"],
    "HomeRailKey": ["new", "promo", "bestsellers"],
    "HomeSectionKey": ["spotlight", "new", "promo", "bestsellers", "categories", "specialists"],
    "HomePickIssue": ["hidden", "no_image", "not_promo"],
}
# Product scenes and screen-fit renditions (admin §2.3 / §2.20).
SCENES_TABLE: dict[str, list[str]] = {
    "ProductImageSource": ["upload", "studio", "ai_scene"],
    "RenditionMode": ["auto", "manual"],
    "SceneTemplateKind": ["studio", "ai_scene"],
    "SceneJobKind": ["studio", "ai_scene", "fit", "preview", "banner", "template", "hero"],
    "SceneJobOutcome": ["pending", "accepted", "discarded", "expired"],
}
# Customer tags (admin §2.6: ``customer-tags/``).
CUSTOMER_TAG_TABLE: dict[str, list[str]] = {
    "CustomerTagColor": ["gold", "green", "blue", "red", "purple", "gray"],
}
# First-party analytics (``POST events/``; feat/wishlist-analytics).
ANALYTICS_TABLE: dict[str, list[str]] = {
    "AnalyticsEventName": [
        "page_view",
        "search",
        "search_suggestion_click",
        "filter_apply",
        "product_view",
        "add_to_cart",
        "remove_from_cart",
        "wishlist_add",
        "wishlist_remove",
        "share",
        "checkout_start",
        "purchase",
        "booking_start",
        "booking_confirmed",
        "booking_rescheduled",
        "reorder",
    ],
}
ALL_TABLES = {
    **CONTRACT_TABLE,
    **CUSTOMER_TABLE,
    **DELIVERY_TABLE,
    **STAFF_TABLE,
    **AUDIT_RANGE_TABLE,
    **ASSISTANT_TABLE,
    **HOME_TABLE,
    **SCENES_TABLE,
    **CUSTOMER_TAG_TABLE,
    **ANALYTICS_TABLE,
}


def test_every_contract_enum_has_the_contract_literals() -> None:
    """Contract 3.1: "Enums: literals from §3, identical to the frontend"."""
    for name, literals in ALL_TABLES.items():
        enum = getattr(enums, name)
        assert issubclass(enum, TextChoices), name
        assert list(enum.values) == literals, name
    assert {enum.__name__ for enum in enums.CONTRACT_ENUMS} == set(ALL_TABLES)
    assert len(CONTRACT_TABLE["OrderEventType"]) == 18


def test_enum_name_overrides_point_at_values() -> None:
    """Each ``<Name>Enum`` component is pinned to the enum's literal list (``.values``)."""
    overrides = enums.enum_name_overrides()
    assert overrides["OrderStatusEnum"] == "glowderma.core.enums.OrderStatus.values"
    assert set(overrides) == {f"{name}Enum" for name in ALL_TABLES}
    assert len(set(overrides.values())) == len(overrides)


def test_enum_overrides_hash_like_the_schema_hook() -> None:
    """Regression: the hook hashes ``(value, value)`` pairs (hooks.py), so ``.values`` must match it and the
    label hack (``label == value``) is not needed; the labels are free to be the ops console's Uzbek texts."""
    assert enums.OrderStatus.AWAITING_PAYMENT.label == "To‘lov kutilmoqda"
    assert enums.OrderStatus.choices[0] == ("awaiting_payment", "To‘lov kutilmoqda")
    for enum in enums.CONTRACT_ENUMS:
        field_side = list_hash([(value, value) for value in enum.values])
        assert field_side == list_hash([(value, value) for value in enum.values if value not in ("", None)])
        assert field_side != list_hash(list(enum.choices)), enum.__name__
    assert set(enums.enum_name_overrides()) <= set(spectacular_settings.ENUM_NAME_OVERRIDES)


def test_customer_enums_have_choice_sets_of_their_own() -> None:
    """Customer contract §3: drf-spectacular 0.30 refuses two override names for one choice set, so no new
    enum repeats another one's literals (the device platform reuses ``OrderChannel`` instead of a copy) and
    the staff ``SocialProviderEnum`` (google, facebook) stays distinct from ``CustomerSocialProviderEnum``."""
    choice_sets = [frozenset(enum.values) for enum in enums.CONTRACT_ENUMS]
    assert len(choice_sets) == len(set(choice_sets))
    assert not hasattr(enums, "DevicePlatform")
    overrides = spectacular_settings.ENUM_NAME_OVERRIDES
    assert overrides["SocialProviderEnum"] == ["google", "facebook"]
    assert overrides["CustomerSocialProviderEnum"] == "glowderma.core.enums.CustomerSocialProvider.values"
