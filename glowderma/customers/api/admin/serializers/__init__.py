"""Admin serializers of `customers` (contract §2.6; display rules §5.3), one subject per module: ``listing``
(the list query), ``card`` (the customer card), ``cashback`` (the adjustment), ``notes``, ``tags`` and
``appointments`` (the card's CRM), ``sessions`` and ``home`` (the «Bosh sahifa» landing sections).

Every serializer reads the frozen rows of ``loyalty.selectors`` / ``customers.selectors`` (attributes named as
the contract keys); none touches another module's ORM row except the annotated ``Customer`` of the list.
``CustomerListItem`` is declared once, by ``notifications`` (the segment members list returns the same shape),
and the list view renders with it over rows annotated by ``loyalty.selectors.list_annotations()``.
"""

from glowderma.customers.api.admin.serializers.appointments import (
    CustomerHistoryAppointmentSerializer,
    CustomerHistoryRefSerializer,
)
from glowderma.customers.api.admin.serializers.card import (
    CustomerCardSerializer,
    CustomerDeviceRowSerializer,
    CustomerDeviceSerializer,
    CustomerGroupSerializer,
    CustomerTierSerializer,
    CustomerTotalsSerializer,
    LedgerEntrySerializer,
    NextTierSerializer,
    OnlineOrdersSerializer,
    PurchaseSerializer,
)
from glowderma.customers.api.admin.serializers.cashback import (
    REASON_MAX_LENGTH,
    REASON_MIN_LENGTH,
    CashbackAdjustmentDirectionSerializer,
    CashbackAdjustmentResultSerializer,
    CashbackAdjustmentSerializer,
)
from glowderma.customers.api.admin.serializers.hero import (
    CropField,
    HeroBenefitSerializer,
    HeroContentSerializer,
    HeroPictureQuerySerializer,
    HeroPictureSerializer,
    HeroSlideCreateSerializer,
    HeroSlideOrderSerializer,
    HeroSlidePatchSerializer,
    HeroSlideProductSerializer,
    HeroSlideSerializer,
    HeroSlidesQuerySerializer,
    HeroSlidesSerializer,
)
from glowderma.customers.api.admin.serializers.home import (
    HomeSectionItemSerializer,
    HomeSectionSerializer,
    HomeSectionsSerializer,
    HomeSectionWriteSerializer,
)
from glowderma.customers.api.admin.serializers.listing import (
    CustomerListQuerySerializer,
)
from glowderma.customers.api.admin.serializers.notes import (
    NOTE_MAX_LENGTH,
    CustomerNoteSerializer,
    CustomerNoteWriteSerializer,
)
from glowderma.customers.api.admin.serializers.sessions import (
    AdminCustomerSessionSerializer,
)
from glowderma.customers.api.admin.serializers.tags import (
    CustomerTagIdsSerializer,
    CustomerTagOrderSerializer,
    CustomerTagPatchSerializer,
    CustomerTagResultsSerializer,
    CustomerTagSerializer,
    CustomerTagWriteSerializer,
)

__all__ = [
    "NOTE_MAX_LENGTH",
    "AdminCustomerSessionSerializer",
    "CustomerHistoryRefSerializer",
    "CustomerHistoryAppointmentSerializer",
    "CustomerNoteSerializer",
    "CustomerNoteWriteSerializer",
    "CustomerTagIdsSerializer",
    "CustomerTagOrderSerializer",
    "CustomerTagPatchSerializer",
    "CustomerTagResultsSerializer",
    "CustomerTagSerializer",
    "CustomerTagWriteSerializer",
    "CashbackAdjustmentDirectionSerializer",
    "CashbackAdjustmentResultSerializer",
    "CashbackAdjustmentSerializer",
    "CropField",
    "CustomerCardSerializer",
    "CustomerDeviceRowSerializer",
    "CustomerDeviceSerializer",
    "CustomerGroupSerializer",
    "CustomerListQuerySerializer",
    "CustomerTierSerializer",
    "CustomerTotalsSerializer",
    "HeroBenefitSerializer",
    "HeroContentSerializer",
    "HeroPictureQuerySerializer",
    "HeroPictureSerializer",
    "HeroSlideCreateSerializer",
    "HeroSlideOrderSerializer",
    "HeroSlidePatchSerializer",
    "HeroSlideProductSerializer",
    "HeroSlideSerializer",
    "HeroSlidesQuerySerializer",
    "HeroSlidesSerializer",
    "HomeSectionItemSerializer",
    "HomeSectionSerializer",
    "HomeSectionWriteSerializer",
    "HomeSectionsSerializer",
    "LedgerEntrySerializer",
    "NextTierSerializer",
    "OnlineOrdersSerializer",
    "PurchaseSerializer",
    "REASON_MAX_LENGTH",
    "REASON_MIN_LENGTH",
]
