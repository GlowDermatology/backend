"""A customer may reschedule an own appointment: ``rescheduled`` events of source ``customer`` are allowed."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("appointments", "0006_appointment_clinic"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="appointmentevent",
            name="apptevent_source_by_type",
        ),
        migrations.AddConstraint(
            model_name="appointmentevent",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("source", "admin"),
                        ("type__in", ["confirmed", "rejected", "attended", "rescheduled"]),
                    ),
                    ("type__in", ["requested", "cancelled"]),
                    models.Q(("source", "customer"), ("type", "rescheduled")),
                    _connector="OR",
                ),
                name="apptevent_source_by_type",
            ),
        ),
    ]
