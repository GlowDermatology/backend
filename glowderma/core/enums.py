"""Contract enumerations (admin API v1, section 3.1).

Every class is a Django ``TextChoices`` whose values are the contract literals, copied verbatim.
Class names are the contract enum names so that the OpenAPI component for each one is
``<Name>Enum`` (see :func:`enum_name_overrides`). The members stored on models carry Uzbek labels for the ops
console (its choice filters, status columns and change pages); the API never sends a label and the OpenAPI
schema lists the values only (``.values`` in the serializers and the overrides). The admin-API exports use
:mod:`glowderma.core.labels`, whose texts these labels repeat (``core/tests/test_console_i18n.py``).
"""

from django.db.models import TextChoices


class OrderStatus(TextChoices):
    AWAITING_PAYMENT = "awaiting_payment", "To‘lov kutilmoqda"
    PROCESSING = "processing", "Jarayonda"
    HANDED_TO_COURIER = "handed_to_courier", "Kuryerga topshirildi"
    DELIVERED = "delivered", "Yetkazildi"
    CANCELLED = "cancelled", "Bekor qilindi"


class PaymentStatus(TextChoices):
    PENDING = "pending", "Kutilmoqda"
    PAID = "paid", "To‘langan"
    FAILED = "failed", "Muvaffaqiyatsiz"
    REFUNDED = "refunded", "Qaytarilgan"


class PaymentProvider(TextChoices):
    CLICK = "click", "Click"
    PAYME = "payme", "Payme"
    UZUM = "uzum", "Uzum"
    ALIFPAY = "alifpay", "Alifpay"
    UZUM_NASIYA = "uzum_nasiya", "Uzum Nasiya"


class FulfilmentMethod(TextChoices):
    DELIVERY = "delivery", "Yetkazib berish"
    PICKUP = "pickup", "Olib ketish"


class OrderChannel(TextChoices):
    IOS = "ios", "iOS"
    ANDROID = "android", "Android"
    # The customer website (B-W1): its server-side BFF sends ``X-GD-Platform: web``; no app version floor.
    WEB = "web", "Veb-sayt"


class OrderPeriod(TextChoices):
    TODAY = "today"
    WEEK = "week"
    MONTH = "month"
    ALL = "all"


class EventSource(TextChoices):
    SYSTEM = "system", "Tizim"
    BTS = "bts", "BTS"
    ADMIN = "admin", "Admin"
    YANDEX = "yandex", "Yandex Dostavka"


class OrderEventType(TextChoices):
    ORDER_CREATED = "order_created", "Buyurtma yaratildi"
    RESERVATION_CREATED = "reservation_created", "Mahsulot band qilindi"
    PAYMENT_CONFIRMED = "payment_confirmed", "To‘lov tasdiqlandi"
    BILLZ_SALE_RECORDED = "billz_sale_recorded", "Billz savdosi yozildi"
    CASHBACK_CREDITED = "cashback_credited", "Cashback hisoblandi"
    PAYMENT_FAILED = "payment_failed", "To‘lov amalga oshmadi"
    SHIPMENT_CREATED = "shipment_created", "Jo‘natma yaratildi"
    SHIPMENT_FAILED = "shipment_failed", "Jo‘natma yaratilmadi"
    STATUS_CHANGED = "status_changed", "Holat o‘zgardi"
    HANDED_TO_COURIER = "handed_to_courier", "Kuryerga topshirildi"
    DELIVERED = "delivered", "Yetkazildi"
    CANCELLED = "cancelled", "Bekor qilindi"
    RESERVATION_EXPIRED = "reservation_expired", "Band muddati tugadi"
    REFUND_REQUESTED = "refund_requested", "Qaytarish so‘raldi"
    REFUND_SUCCEEDED = "refund_succeeded", "Pul qaytarildi"
    REFUND_FAILED = "refund_failed", "Qaytarib bo‘lmadi"
    # Yandex Delivery: the courier could not hand the parcel over / the parcel came back to the warehouse
    DELIVERY_FAILED = "delivery_failed", "Yetkazib bo‘lmadi"
    SHIPMENT_RETURNED = "shipment_returned", "Jo‘natma qaytdi"


class CancellationReason(TextChoices):
    RESERVATION_EXPIRED = "reservation_expired", "Band muddati tugadi"
    ADMIN = "admin", "Admin bekor qildi"
    CUSTOMER_REQUEST = "customer_request", "Mijoz bekor qildi"


class ShipmentState(TextChoices):
    NOT_REQUIRED = "not_required"
    NOT_CREATED = "not_created"
    FAILED = "failed"
    CREATED = "created"


class ShipmentVia(TextChoices):
    WEBHOOK = "webhook", "Webhook"
    POLLING = "polling", "So‘rov (polling)"


class RefundState(TextChoices):
    REQUESTED = "requested", "Qaytarish so‘raldi"
    SUBMITTING = "submitting", "Qaytarilmoqda"
    SUCCEEDED = "succeeded", "Qaytarildi"
    FAILED = "failed", "Qaytarib bo‘lmadi"
    MANUAL_REQUIRED = "manual_required", "Qo‘lda qaytarish kerak"
    UNKNOWN = "unknown", "Holat noma’lum · tekshiring"


class RefundManualReason(TextChoices):
    """Why a refund is ``manual_required`` (admin contract §2.2 ``Refund.manual_reason``, §4)."""

    PAYME = "payme", "Payme kabinetida"  # Payme refunds are cabinet refunds
    NO_PAYDOC = (
        "no_paydoc",
        "Click paydoc yo‘q",
    )  # a Click payment without click_paydoc_id: Click cannot reverse it
    FAKE_MODE = "fake_mode", "Click sinov rejimida"  # the Click port is fake under the production settings
    UZUM_FAKE = "uzum_fake", "Uzum sinov rejimida"  # the Uzum port is fake under the production settings
    ALIFPAY_FAKE = (
        "alifpay_fake",
        "Alifpay sinov rejimida",
    )  # the Alifpay port is fake under the production settings
    UZUM_NASIYA_FAKE = (
        "uzum_nasiya_fake",
        "Uzum Nasiya sinov rejimida",
    )  # the Uzum Nasiya port is fake under the production settings
    UZUM_NASIYA_CANCEL_REFUSED = (
        "uzum_nasiya_cancel_refused",
        "Uzum Nasiya shartnomani bekor qilmadi",
    )  # Nasiya refuses to cancel the contract (already delivered / active too long): settle in its cabinet


class CashbackHoldState(TextChoices):
    ACTIVE = "active", "Faol"
    CAPTURED = "captured", "Yechildi"
    RELEASED = "released", "Bo‘shatildi"


class OrderCashbackKind(TextChoices):
    DEBIT = "debit"
    CREDIT = "credit"
    REVERSAL = "reversal"


class LedgerKind(TextChoices):
    CREDIT = "credit", "Hisoblandi"
    DEBIT = "debit", "Ishlatildi"
    ADJUSTMENT = "adjustment", "Tuzatish"
    REVERSAL = "reversal", "Qaytarildi"


class LedgerSourceType(TextChoices):
    ORDER = "order", "Buyurtma"
    BILLZ_SALE = "billz_sale", "Billz savdosi"
    ADMIN = "admin", "Admin"


class AdjustmentDirection(TextChoices):
    ADD = "add"
    SUBTRACT = "subtract"


class PurchaseSource(TextChoices):
    ONLINE = "online", "Onlayn"
    STORE_QR = "store_qr", "Do‘kon (QR)"


class RateBasis(TextChoices):
    BEFORE_PURCHASE = "before_purchase", "Xariddan oldingi summa"
    WITH_PURCHASE = "with_purchase", "Xarid bilan birga"


class PolicyVersionState(TextChoices):
    ACTIVE = "active"
    SCHEDULED = "scheduled"
    EXPIRED = "expired"
    SUPERSEDED = "superseded"


class TierWarning(TextChoices):
    GAP = "gap"
    UNCOVERED_ABOVE = "uncovered_above"


class ProductStatus(TextChoices):
    ACTIVE = "active", "Faol"
    HIDDEN = "hidden", "Yashirin"


class ProductChangeKind(TextChoices):
    CREATED = "created", "Yaratildi"
    PRICE_CHANGED = "price_changed", "Narx o‘zgardi"
    ACTIVATED = "activated", "Faollashtirildi"
    HIDDEN = "hidden", "Yashirildi"
    PROMO_ADDED = "promo_added", "Aksiya qo‘shildi"
    PROMO_REMOVED = "promo_removed", "Aksiya olib tashlandi"
    UPDATED = "updated", "Yangilandi"


class ProductOrdering(TextChoices):
    DEFAULT = "default"
    NAME = "name"
    NAME_DESC = "-name"


class ProductStockFilter(TextChoices):
    """``GET products/?stock=``: ``out`` = no stock left, ``low`` = 0 < stock <= ``LOW_STOCK_THRESHOLD``."""

    LOW = "low"
    OUT = "out"


class ProductBulkAction(TextChoices):
    """``POST products/bulk/`` ``action``."""

    PUBLISH = "publish"
    HIDE = "hide"
    SET_CATEGORY = "set_category"
    SET_PROMO = "set_promo"
    CLEAR_PROMO = "clear_promo"


class ContentLanguage(TextChoices):
    UZ = "uz", "O‘zbekcha"
    RU = "ru", "Ruscha"
    EN = "en", "Inglizcha"


class CustomerStatus(TextChoices):
    ACTIVE = "active", "Faol"
    DELETED = "deleted", "O‘chirilgan"


class SpecialistRole(TextChoices):
    DERMATOLOGIST = "dermatologist", "Dermatolog"
    COSMETOLOGIST = "cosmetologist", "Kosmetolog"


class ServiceCategory(TextChoices):
    """The discipline of a bookable service (FND-7): the counterpart of the specialist's ``role``."""

    DERMATOLOGY = "dermatology", "Dermatologiya"
    COSMETOLOGY = "cosmetology", "Kosmetologiya"


class DirectoryOrdering(TextChoices):
    """``ordering`` of the admin ``specialists/`` list (default ``position``)."""

    POSITION = "position"
    NAME = "name"
    NAME_DESC = "-name"
    CREATED_AT = "created_at"
    CREATED_AT_DESC = "-created_at"


class AppointmentStatus(TextChoices):
    REQUESTED = "requested", "So‘ralgan"
    CONFIRMED = "confirmed", "Tasdiqlangan"
    REJECTED = "rejected", "Rad etilgan"
    ATTENDED = "attended", "Kelgan"
    # Not in the M1 admin contract: customers cancel their own appointments in M2.
    CANCELLED = "cancelled", "Bekor qilingan"


class AppointmentAction(TextChoices):
    CONFIRM = "confirm"
    REJECT = "reject"
    ATTEND = "attend"


class RequestedVia(TextChoices):
    APP = "app", "Ilova"
    ADMIN = "admin", "Admin"


class BlockKind(TextChoices):
    BUSY = "busy", "Band"
    OFF = "off", "Dam olish"


class NotificationKind(TextChoices):
    PROMO = "promo", "Aksiya"
    GENERAL = "general", "Umumiy"


class NotificationState(TextChoices):
    """Campaign approval workflow (admin contract §2.8): ``draft`` → ``tested`` → ``scheduled`` (approved,
    waiting for ``dispatch_after``) → ``sending`` → ``sent``; ``stopping`` (emergency stop) ends in
    ``partially_sent`` or ``cancelled``; a dead batch ends in ``partially_sent`` or ``failed``."""

    DRAFT = "draft", "Qoralama"
    TESTED = "tested", "Test tasdiqlangan"
    SCHEDULED = "scheduled", "Rejalashtirilgan"
    SENDING = "sending", "Yuborilmoqda"
    STOPPING = "stopping", "To‘xtatilmoqda"
    SENT = "sent", "Yuborildi"
    PARTIALLY_SENT = "partially_sent", "Qisman yuborildi"
    CANCELLED = "cancelled", "Bekor qilindi"
    FAILED = "failed", "Yuborilmadi"


class AudienceType(TextChoices):
    ALL = "all", "Hamma"
    SEGMENT = "segment", "Segment"
    CUSTOMER = "customer", "Bitta mijoz"


class LinkKind(TextChoices):
    NONE = "none", "Havolasiz"
    PRODUCT = "product", "Mahsulot"
    URL = "url", "Havola (URL)"  # gap ADM-10.1: an https link (Campaign.link_url, decision GC-3)


class BannerLinkKind(TextChoices):
    NONE = "none", "Havolasiz"
    PRODUCT = "product", "Mahsulot"
    CATEGORY = "category", "Kategoriya"
    URL = "url", "Havola (URL)"  # gap X-BANNER-URL: an https link (Banner.link_url, decision GC-3)


class TemplateStatus(TextChoices):
    PROCESSING = "processing", "Jarayonda"
    HANDED_TO_COURIER = "handed_to_courier", "Kuryerga topshirildi"
    DELIVERED = "delivered", "Yetkazildi"
    CANCELLED = "cancelled", "Bekor qilindi"


class DashboardRange(TextChoices):
    TODAY = "today"
    WEEK = "week"
    MONTH = "month"
    CUSTOM = "custom"


class DashboardBucket(TextChoices):
    HOUR = "hour"
    DAY = "day"


class CustomerTagColor(TextChoices):
    """Colour tokens of a customer tag (the panel maps them to its palette)."""

    GOLD = "gold", "Oltin"
    GREEN = "green", "Yashil"
    BLUE = "blue", "Ko‘k"
    RED = "red", "Qizil"
    PURPLE = "purple", "Binafsha"
    GRAY = "gray", "Kulrang"


class JobKind(TextChoices):
    BILLZ_IMPORT = "billz_import", "Billz importi"


class JobState(TextChoices):
    QUEUED = "queued", "Navbatda"
    RUNNING = "running", "Bajarilmoqda"
    SUCCEEDED = "succeeded", "Muvaffaqiyatli"
    FAILED = "failed", "Xato bilan tugadi"


# --- AI product content assistant (glowderma.assistant) ---


class AssistantMode(TextChoices):
    FILL_MISSING = "fill_missing", "Bo‘sh maydonlarni to‘ldirish"
    LANGUAGES = "languages", "Yetishmayotgan tillar"
    IMPROVE = "improve", "Tanlangan matnlarni yaxshilash"
    PHOTOS = "photos", "Rasmlardan ma’lumot"
    HERO = "hero", "Karusel slaydi matni"  # a hero slide's texts (taken into the slide's form, never applied)
    TEST = "test", "Sinov"  # a prompt test from the ops console (never one of the admin panel's jobs)


class AssistantJobOutcome(TextChoices):
    PENDING = "pending", "Ko‘rib chiqilmoqda"
    APPLIED = "applied", "Qo‘llandi"
    PARTIAL = "partial", "Qisman qo‘llandi"
    DISCARDED = "discarded", "Bekor qilindi"


class AssistantImproveGoal(TextChoices):
    PROFESSIONAL = "professional", "Professionalroq"
    CLEAR = "clear", "Tushunarliroq"
    NATURAL = "natural", "Tabiiyroq"
    SEO = "seo", "SEO uchun"
    SHORTER = "shorter", "Qisqaroq"


class AssistantProvider(TextChoices):
    GEMINI = "gemini", "Google Gemini"
    BRIA = "bria", "Bria"


# --- product scenes and screen-fit renditions (glowderma.assistant.scenes, glowderma.catalog) ---


class ProductImageSource(TextChoices):
    UPLOAD = "upload", "Yuklangan"
    STUDIO = "studio", "Studiya sahnasi"
    AI_SCENE = "ai_scene", "AI sahnasi"


class RenditionMode(TextChoices):
    AUTO = "auto", "Avtomatik"
    MANUAL = "manual", "Qo‘lda"


class SceneTemplateKind(TextChoices):
    STUDIO = "studio", "Studiya"
    AI_SCENE = "ai_scene", "AI sahnasi"


class SceneJobKind(TextChoices):
    STUDIO = "studio", "Studiya sahnasi"
    AI_SCENE = "ai_scene", "AI sahnasi"
    FIT = "fit", "Ekranlarga moslash"
    PREVIEW = "preview", "Shablon namunasi"  # the console's sample picture of a template (no product)
    BANNER = "banner", "Banner rasmi"  # a home-screen banner's image (products from the catalog, or none)
    TEMPLATE = "template", "Shablonni saqlash"  # an edited template's AI check, then the save (no image)
    HERO = "hero", "Karusel rasmi"  # a hero slide's picture: one product in a scene with room for the text


class SceneReferenceSource(TextChoices):
    UPLOAD = "upload", "Yuklangan"
    GENERATED = "generated", "Tavsifdan yaratilgan"


class SceneJobOutcome(TextChoices):
    PENDING = "pending", "Ko‘rib chiqilmoqda"
    ACCEPTED = "accepted", "Qabul qilindi"
    DISCARDED = "discarded", "Bekor qilindi"
    EXPIRED = "expired", "Muddati o‘tdi"


class SceneImageProvider(TextChoices):
    """Who paints an AI scene's background; each uses its own key (AI provayderlar)."""

    GEMINI = "gemini", "Google Gemini (Nano Banana)"
    BRIA = "bria", "Bria (Fibo 2)"


class SceneSegmenter(TextChoices):
    GEMINI_MATTE = "gemini_matte", "Gemini (yashil fon)"
    BRIA = "bria", "Bria RMBG"
    GEMINI_JSON = "gemini_json", "Gemini (segmentatsiya JSON)"


class PromptPurpose(TextChoices):
    DESCRIBE = "describe", "Tavsif yozish"
    TRANSLATE = "translate", "Tillarga moslashtirish"
    IMPROVE = "improve", "Matnni yaxshilash"
    SEO = "seo", "SEO matnlari"
    IMAGE_EXTRACT = "image_extract", "Rasmdan ma’lumot olish"


class PromptVersionStatus(TextChoices):
    DRAFT = "draft", "Qoralama"
    TESTED = "tested", "Sinovdan o‘tgan"
    ACTIVE = "active", "Faol"
    RETIRED = "retired", "Arxivda"


class CredentialTestStatus(TextChoices):
    UNKNOWN = "unknown", "Tekshirilmagan"
    PENDING = "pending", "Tekshirilmoqda"
    OK = "ok", "Ishlayapti"
    FAILED = "failed", "Xato"


class BillzImportMode(TextChoices):
    DELTA = "delta"
    FULL = "full"


class StaffRole(TextChoices):
    ADMIN = "admin", "Admin"
    SPECIALIST = "specialist", "Mutaxassis"


class SessionRevokeReason(TextChoices):
    LOGOUT = "logout", "Chiqish"
    EXPIRED = "expired", "Muddati tugadi"
    PASSWORD_CHANGED = "password_changed", "Parol o‘zgartirildi"  # noqa: S105
    DEACTIVATED = "deactivated", "Hisob faolsizlantirildi"
    REPLACED = "replaced", "Yangi sessiya bilan almashtirildi"
    ADMIN_REVOKED = "admin_revoked", "Admin tugatdi"
    # M2 (customer contract §2.1.6): an old customer refresh token came back after the grace window.
    REFRESH_REUSED = "refresh_reused", "Eski token qayta ishlatildi"


class LogoutScope(TextChoices):
    CURRENT = "current"
    OTHERS = "others"
    ALL = "all"


class ExportFormat(TextChoices):
    CSV = "csv"
    XLSX = "xlsx"


class IntegrationMode(TextChoices):
    """A provider adapter's mode (``*_MODE`` settings): ``settings/`` integrations, ``health/?ready=1``."""

    FAKE = "fake"
    LIVE = "live"


# --- Customer API (M2, customer contract §3) --------------------------------------------------------------
# Every class below has a choice set of its own: drf-spectacular 0.30 refuses two override names for one set
# (``--fail-on-warn``), which is why the device platform reuses ``OrderChannel`` instead of a second enum.


class OtpPurpose(TextChoices):
    REGISTER = "register"
    LOGIN_NEW_DEVICE = "login_new_device"
    RESET_PASSWORD = "reset_password"  # noqa: S105
    LINK_SOCIAL = "link_social"
    VERIFY_EMAIL = "verify_email"  # hybrid identity: me/email/code/ (e-mail only)
    ATTACH_PHONE = "attach_phone"  # hybrid identity: me/phone/code/ (SMS only)


class NextStep(TextChoices):
    VERIFY_DEVICE = "verify_device"
    VERIFY_PHONE = "verify_phone"


class CustomerSocialProvider(TextChoices):
    """Customer social sign-in providers; the staff routes keep their own ``SocialProviderEnum``."""

    GOOGLE = "google", "Google"
    FACEBOOK = "facebook", "Facebook"
    APPLE = "apple", "Apple"


class SocialTokenType(TextChoices):
    ID_TOKEN = "id_token"  # noqa: S105
    ACCESS_TOKEN = "access_token"  # noqa: S105


class StockStatus(TextChoices):
    IN_STOCK = "in_stock"
    OUT_OF_STOCK = "out_of_stock"


class CustomerProductOrdering(TextChoices):
    DEFAULT = "default"
    PRICE = "price"
    PRICE_DESC = "-price"
    NAME = "name"


class CartLineStatus(TextChoices):
    OK = "ok"
    INSUFFICIENT = "insufficient"
    OUT_OF_STOCK = "out_of_stock"
    UNAVAILABLE = "unavailable"


class OrderScope(TextChoices):
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    ALL = "all"


class CustomerRefundState(TextChoices):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"


class CashbackEarnedState(TextChoices):
    NONE = "none"
    CREDITED = "credited"
    REVERSED = "reversed"


class TimelineType(TextChoices):
    ORDER_CREATED = "order_created"
    PAYMENT_CONFIRMED = "payment_confirmed"
    PAYMENT_FAILED = "payment_failed"
    SHIPMENT_CREATED = "shipment_created"
    HANDED_TO_COURIER = "handed_to_courier"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    REFUND_IN_PROGRESS = "refund_in_progress"
    REFUND_SUCCEEDED = "refund_succeeded"
    # Yandex Delivery (added values: a released app shows an unknown type generically)
    DELIVERY_FAILED = "delivery_failed"
    SHIPMENT_RETURNED = "shipment_returned"


class ProgressStep(TextChoices):
    PLACED = "placed"
    PAID = "paid"
    WITH_COURIER = "with_courier"
    DELIVERED = "delivered"
    PICKED_UP = "picked_up"
    CANCELLED = "cancelled"


class ProgressState(TextChoices):
    DONE = "done"
    CURRENT = "current"
    UPCOMING = "upcoming"
    SKIPPED = "skipped"


class LedgerSource(TextChoices):
    ONLINE = "online"
    STORE = "store"
    ADMIN = "admin"


class AppointmentScope(TextChoices):
    UPCOMING = "upcoming"
    PAST = "past"


class CalendarDayStatus(TextChoices):
    """``GET specialists/{id}/calendar/`` day status: ``off`` = the specialist does not work that day (no
    hours, closure, blocked period or day off), ``full`` = working but no free slot, else ``available``."""

    AVAILABLE = "available"
    FULL = "full"
    OFF = "off"


class AppointmentCancelledBy(TextChoices):
    """The literals of ``appointments.Appointment.CancelledBy``."""

    CUSTOMER = "customer"
    ADMIN = "admin"


class InboxKind(TextChoices):
    """The literals of ``notifications.InboxNotification.Kind``."""

    PROMO = "promo"
    GENERAL = "general"
    ORDER_STATUS = "order_status"
    APPOINTMENT = "appointment"


class InboxLinkKind(TextChoices):
    NONE = "none"
    PRODUCT = "product"
    ORDER = "order"
    APPOINTMENT = "appointment"
    URL = "url"  # a campaign's https link (gap ADM-10.1)


class PushDataType(TextChoices):
    """FCM ``data.type`` (customer contract §2.14.2)."""

    ORDER_STATUS = "order_status"
    APPOINTMENT = "appointment"
    CAMPAIGN = "campaign"
    ACCOUNT_SECURITY = "account_security"
    SESSION_REPLACED = "session_replaced"


class OtpChannel(TextChoices):
    """Where a new-device code can be sent (``auth/login/`` ``otp_channel``, ``NextStep.channels``)."""

    SMS = "sms"
    EMAIL = "email"


class AccountSecurityEvent(TextChoices):
    SOCIAL_LINKED = "social_linked"
    SOCIAL_UNLINKED = "social_unlinked"
    PASSWORD_RESET = "password_reset"  # noqa: S105
    PASSWORD_CHANGED = "password_changed"  # noqa: S105
    # hybrid identity (B-W2): added values; an app that does not know them shows the inbox text as is
    PHONE_ATTACHED = "phone_attached"
    EMAIL_ATTACHED = "email_attached"


# --- B-W1 SEO checklist (admin contract §2.3, §2.4 ``seo_status``) ----------------------------------------


class SeoSeverity(TextChoices):
    ERROR = "error"  # the page is weak in search results until fixed
    WARNING = "warning"
    INFO = "info"  # a fallback is used; fine, but a hand-written text is better


class SeoIssueCode(TextChoices):
    NAME_MISSING = "name_missing"
    NAME_TRANSLATION_MISSING = "name_translation_missing"
    DESCRIPTION_MISSING = "description_missing"
    DESCRIPTION_SHORT = "description_short"
    IMAGES_MISSING = "images_missing"
    ALT_TEXT_FALLBACK = "alt_text_fallback"
    CATEGORY_MISSING = "category_missing"
    SEO_TITLE_MISSING = "seo_title_missing"
    SEO_TITLE_SHORT = "seo_title_short"
    SEO_TITLE_LONG = "seo_title_long"
    SEO_DESCRIPTION_MISSING = "seo_description_missing"
    SEO_DESCRIPTION_SHORT = "seo_description_short"
    SEO_DESCRIPTION_LONG = "seo_description_long"
    IMAGE_MISSING = "image_missing"
    NO_ACTIVE_PRODUCTS = "no_active_products"


# --- Yandex Delivery (docs/integrations/yandex-delivery.md) ------------------------------------------------


class DeliveryProvider(TextChoices):
    """The carrier of a delivery order's shipment; a row without one (every pre-Yandex order) is ``bts``."""

    BTS = "bts", "BTS pochta"
    YANDEX = "yandex", "Yandex Dostavka"


class DeliveryMethod(TextChoices):
    """The service level of a Yandex delivery (Standard = ``courier`` class, Express = ``express``)."""

    STANDARD = "standard", "Standart"
    EXPRESS = "express", "Ekspress"


class ShipmentStage(TextChoices):
    """The finer progress of a Yandex shipment (the order status stays the coarse one, decision 8)."""

    AWAITING_DISPATCH = "awaiting_dispatch", "Kuryer chaqirilishini kutmoqda"
    COURIER_REQUESTED = "courier_requested", "Kuryer qidirilmoqda"
    COURIER_ASSIGNED = "courier_assigned", "Kuryer biriktirildi"
    COURIER_ARRIVED = "courier_arrived", "Kuryer omborga keldi"
    IN_TRANSIT = "in_transit", "Yo‘lda"
    AT_DESTINATION = "at_destination", "Kuryer manzilda"
    DELIVERED = "delivered", "Topshirildi"
    RETURNING = "returning", "Omborga qaytarilmoqda"
    RETURNED = "returned", "Omborga qaytdi"
    CANCELLED = "cancelled", "Bekor qilindi"
    FAILED = "failed", "Kuryer topilmadi yoki xato"


class DeliveryIssueKind(TextChoices):
    """A delivery case staff must look at (the ``DeliveryIssue`` queue, plan §3.9)."""

    DISPATCH_FAILED = "dispatch_failed", "Kuryer chaqirilmadi"
    DISPATCH_UNKNOWN = "dispatch_unknown", "Kuryer chaqiruvi noaniq"
    DISPATCH_REVIEW = "dispatch_review", "Narxni tasdiqlash kerak"
    DELIVERY_FAILED = "delivery_failed", "Yetkazib bo‘lmadi"
    RETURN_PENDING = "return_pending", "Qaytish kutilmoqda"
    PREPARATION_OVERDUE = "preparation_overdue", "Tayyorlash kechikdi"
    CANCEL_INCOMPLETE = "cancel_incomplete", "Bekor qilish tugallanmadi"
    PARCEL_UNACCOUNTED = "parcel_unaccounted", "Jo‘natma nazoratdan chiqdi"
    INCIDENT = "incident", "Hodisa"


class DeliveryIssueState(TextChoices):
    OPEN = "open", "Ochiq"
    RESOLVED = "resolved", "Hal qilindi"


class DeliveryUnavailableReason(TextChoices):
    """Why a delivery option cannot be chosen at checkout (``options[].unavailable_reason``)."""

    COORDINATES_REQUIRED = "coordinates_required", "Xaritada nuqta belgilanmagan"
    PROVIDER_UNAVAILABLE = "provider_unavailable", "Yetkazib beruvchi javob bermadi"
    OUT_OF_ZONE = "out_of_zone", "Manzil xizmat hududidan tashqarida"
    METHOD_DISABLED = "method_disabled", "Usul o‘chirilgan"
    TOO_HEAVY = "too_heavy", "Jo‘natma juda og‘ir"
    WAREHOUSE_CLOSED = "warehouse_closed", "Ombor yopiq"
    DISPATCH_SUSPENDED = "dispatch_suspended", "Jo‘natish to‘xtatilgan"
    NOT_CONFIGURED = "not_configured", "Sozlanmagan"


# Staff invite and forced password change (admin contract §2.1, §2.16; feat/admin-ux).
class StaffPasswordDelivery(TextChoices):
    TEMPORARY_PASSWORD = "temporary_password", "Vaqtinchalik parol"  # noqa: S105 - a delivery mode
    EMAIL_LINK = "email_link", "E-pochta havolasi"
    BOTH = "both", "Ikkalasi"


class StaffPasswordPurpose(TextChoices):
    INVITE = "invite", "Taklif"
    RESET = "reset", "Parolni tiklash"


class StaffInviteState(TextChoices):
    NONE = "none", "Havola yo‘q"
    PENDING = "pending", "Kutilmoqda"
    EXPIRED = "expired", "Muddati o‘tgan"
    USED = "used", "Ishlatilgan"
    REVOKED = "revoked", "Bekor qilingan"


# Audit log tiers (admin contract §2.13 ``audit-log/facets/``; ``core.audit_scopes``; feat/admin-ux).
class AuditViewerTier(TextChoices):
    STAFF = "staff", "Oddiy xodim"
    MANAGER = "manager", "Menejer"
    SUPERUSER = "superuser", "Superadmin"


# ``GET appointments/range/?detail=`` (admin contract §2.9; feat/admin-ux).
class AppointmentRangeDetail(TextChoices):
    COUNTS = "counts", "Faqat sonlar"
    FULL = "full", "To‘liq"


# ``GET home/`` (the storefront landing page): why a product is in the spotlight, and the product rails.
class HomeSpotlightReason(TextChoices):
    PROMO = "promo", "Aksiya"
    NEW = "new", "Yangi"
    BESTSELLER = "bestseller", "Ko‘p sotilgan"
    LOW_STOCK = "low_stock", "Kam qolgan"


class HomeRailKey(TextChoices):
    NEW = "new", "Yangi"
    PROMO = "promo", "Aksiya"
    BESTSELLERS = "bestsellers", "Ko‘p sotilganlar"


class HeroSlideStatus(TextChoices):
    """A landing hero slide (admin «Bosh sahifa»): only a published one is shown, inside its dates."""

    DRAFT = "draft", "Qoralama"
    PUBLISHED = "published", "E’lon qilingan"
    ARCHIVED = "archived", "Arxivda"


class HeroSlideStage(TextChoices):
    """Which copy of a slide's content a row is: the one staff edit, or the one the website shows."""

    DRAFT = "draft", "Qoralama"
    LIVE = "live", "Saytdagi"


class HeroSlideIssue(TextChoices):
    """Why a published slide is not on the landing now."""

    SCHEDULED = "scheduled", "Hali boshlanmagan"
    ENDED = "ended", "Muddati tugagan"
    PRODUCT_HIDDEN = "product_hidden", "Mahsulot saytda ko‘rinmaydi"


class HeroLayout(TextChoices):
    """Where a slide's text sits and where its picture keeps the product (the website's allowlist)."""

    EDITORIAL_LEFT = "editorial_left", "Matn chapda"
    EDITORIAL_RIGHT = "editorial_right", "Matn o‘ngda"
    SPOTLIGHT = "spotlight", "Mahsulot markazda"
    CLINICAL = "clinical", "Klinik uslub"


class HeroTone(TextChoices):
    ESPRESSO = "espresso", "To‘q parda, och matn"
    IVORY = "ivory", "Och parda, to‘q matn"


class HeroImageShape(TextChoices):
    DESKTOP = "desktop", "Kompyuter (5:4)"
    MOBILE = "mobile", "Telefon (4:5)"


class HeroBenefitIcon(TextChoices):
    """The icons a slide's benefit may carry (the website draws these and no other)."""

    DROPLET = "droplet", "Tomchi"
    LEAF = "leaf", "Barg"
    SHIELD = "shield", "Qalqon"
    SPARKLES = "sparkles", "Yaltirash"
    SUN = "sun", "Quyosh"
    MOON = "moon", "Oy"
    FEATHER = "feather", "Pat"
    FLASK = "flask", "Kolba"
    HEART = "heart", "Yurak"
    CLOCK = "clock", "Soat"
    LAYERS = "layers", "Qatlamlar"
    WIND = "wind", "Shabada"


class HomeSectionKey(TextChoices):
    """A landing section staff can fill by hand (admin «Bosh sahifa»); one with no picks stays automatic."""

    SPOTLIGHT = "spotlight", "Asosiy karusel"
    NEW = "new", "Yangi kelganlar"
    PROMO = "promo", "Aksiyada"
    BESTSELLERS = "bestsellers", "Ko‘p sotilgan"
    CATEGORIES = "categories", "Nimadan boshlaymiz?"
    SPECIALISTS = "specialists", "Mutaxassislar"


class HomePickIssue(TextChoices):
    """Why a hand-picked item is not on the landing now (it is skipped until it is fixed)."""

    HIDDEN = "hidden", "Saytda ko‘rinmaydi"
    NO_IMAGE = "no_image", "Rasmi yo‘q"
    NOT_PROMO = "not_promo", "Aksiyada emas"


class AnalyticsEventName(TextChoices):
    """First-party analytics events (``POST events/``): the only names the collector keeps."""

    PAGE_VIEW = "page_view", "Sahifa ko‘rildi"
    SEARCH = "search", "Qidiruv"
    SEARCH_SUGGESTION_CLICK = "search_suggestion_click", "Qidiruv taklifi bosildi"
    FILTER_APPLY = "filter_apply", "Filtr qo‘llandi"
    PRODUCT_VIEW = "product_view", "Mahsulot ko‘rildi"
    ADD_TO_CART = "add_to_cart", "Savatga qo‘shildi"
    REMOVE_FROM_CART = "remove_from_cart", "Savatdan olindi"
    WISHLIST_ADD = "wishlist_add", "Sevimlilarga qo‘shildi"
    WISHLIST_REMOVE = "wishlist_remove", "Sevimlilardan olindi"
    SHARE = "share", "Ulashildi"
    CHECKOUT_START = "checkout_start", "Buyurtma boshlandi"
    PURCHASE = "purchase", "Xarid"
    BOOKING_START = "booking_start", "Yozilish boshlandi"
    BOOKING_CONFIRMED = "booking_confirmed", "Yozilish tasdiqlandi"
    BOOKING_RESCHEDULED = "booking_rescheduled", "Yozilish ko‘chirildi"
    REORDER = "reorder", "Qayta buyurtma"


CONTRACT_ENUMS: tuple[type[TextChoices], ...] = (
    OrderStatus,
    PaymentStatus,
    PaymentProvider,
    FulfilmentMethod,
    OrderChannel,
    OrderPeriod,
    EventSource,
    OrderEventType,
    CancellationReason,
    ShipmentState,
    ShipmentVia,
    RefundState,
    CashbackHoldState,
    OrderCashbackKind,
    LedgerKind,
    LedgerSourceType,
    AdjustmentDirection,
    PurchaseSource,
    RateBasis,
    PolicyVersionState,
    TierWarning,
    ProductStatus,
    ProductChangeKind,
    ProductOrdering,
    ProductStockFilter,
    ProductBulkAction,
    ContentLanguage,
    CustomerStatus,
    SpecialistRole,
    ServiceCategory,
    DirectoryOrdering,
    AppointmentStatus,
    AppointmentAction,
    RequestedVia,
    BlockKind,
    NotificationKind,
    NotificationState,
    AudienceType,
    LinkKind,
    BannerLinkKind,
    TemplateStatus,
    DashboardRange,
    DashboardBucket,
    AnalyticsEventName,
    JobKind,
    JobState,
    AssistantMode,
    AssistantJobOutcome,
    AssistantImproveGoal,
    BillzImportMode,
    StaffRole,
    SessionRevokeReason,
    LogoutScope,
    ExportFormat,
    IntegrationMode,
    OtpPurpose,
    NextStep,
    CustomerSocialProvider,
    SocialTokenType,
    StockStatus,
    CustomerProductOrdering,
    CartLineStatus,
    OrderScope,
    CustomerRefundState,
    CashbackEarnedState,
    TimelineType,
    ProgressStep,
    ProgressState,
    LedgerSource,
    AppointmentScope,
    CalendarDayStatus,
    AppointmentCancelledBy,
    InboxKind,
    InboxLinkKind,
    PushDataType,
    OtpChannel,
    AccountSecurityEvent,
    SeoSeverity,
    SeoIssueCode,
    DeliveryProvider,
    DeliveryMethod,
    ShipmentStage,
    DeliveryIssueKind,
    DeliveryIssueState,
    DeliveryUnavailableReason,
    StaffPasswordDelivery,
    StaffPasswordPurpose,
    StaffInviteState,
    AuditViewerTier,
    AppointmentRangeDetail,
    HomeSpotlightReason,
    HomeRailKey,
    HomeSectionKey,
    HomePickIssue,
    ProductImageSource,
    RenditionMode,
    SceneTemplateKind,
    SceneJobKind,
    SceneJobOutcome,
    CustomerTagColor,
)


def enum_name_overrides() -> dict[str, str]:
    """``SPECTACULAR_SETTINGS["ENUM_NAME_OVERRIDES"]`` entries: ``<Name>Enum`` -> dotted ``.values`` path.

    drf-spectacular names a component after the field otherwise (``StatusEnum`` for every ``status``
    field), which collides as soon as two serializers use different status enums. The override points
    at ``.values`` (a plain literal list) rather than ``.choices``: drf-spectacular 0.30 hashes
    ``(value, label)`` pairs and the field side hashes ``(value, value)``, so Django's title-case labels
    would never match.
    """
    return {f"{enum.__name__}Enum": f"{__name__}.{enum.__name__}.values" for enum in CONTRACT_ENUMS}
