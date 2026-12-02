"""Customer appointment routes (customer contract §2.11).

**O**: ``specialists/``, ``specialists/{id}/``, ``services/``, ``specialists/{id}/slots/``.
**C**: ``POST appointments/`` (**I**), ``GET me/appointments/`` (**P**), ``GET me/appointments/{id}/``,
``POST appointments/{id}/cancel/`` (**I**), ``POST appointments/{id}/reschedule/`` (**I**); **O**:
``specialists/{id}/calendar/``. The rules live in ``appointments.services`` / ``selectors``;
appointments of another customer or before the history horizon answer 404.

One subject per module: ``catalogue``, ``slots`` and ``bookings``; ``common`` holds the signed-in
customer. Their OpenAPI declarations live in ``glowderma.appointments.api.customer.schemas``.
"""

from glowderma.appointments.api.customer.views.bookings import (
    AppointmentCancelView,
    AppointmentCreateView,
    AppointmentRescheduleView,
    MyAppointmentsViewSet,
)
from glowderma.appointments.api.customer.views.catalogue import (
    ClinicListView,
    ServiceListView,
    SpecialistBySlugView,
    SpecialistDetailView,
    SpecialistListView,
)
from glowderma.appointments.api.customer.views.slots import (
    SpecialistAvailabilityView,
    SpecialistCalendarView,
    SpecialistSlotsView,
)

__all__ = [
    "AppointmentCancelView",
    "AppointmentCreateView",
    "AppointmentRescheduleView",
    "ClinicListView",
    "MyAppointmentsViewSet",
    "ServiceListView",
    "SpecialistAvailabilityView",
    "SpecialistBySlugView",
    "SpecialistCalendarView",
    "SpecialistDetailView",
    "SpecialistListView",
    "SpecialistSlotsView",
]
