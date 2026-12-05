"""Alifpay joins the payment provider choices: state only, no column changes."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("commerce", "0014_uzum_provider"),
    ]

    operations = [
        migrations.AlterField(
            model_name="order",
            name="payment_provider",
            field=models.CharField(
                choices=[("click", "Click"), ("payme", "Payme"), ("uzum", "Uzum"), ("alifpay", "Alifpay")],
                max_length=16,
                verbose_name="to‘lov provayderi",
            ),
        ),
    ]
