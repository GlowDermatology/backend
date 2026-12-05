"""Uzum Nasiya joins the payment provider choices: state only, no column changes."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0009_alifpay_provider"),
    ]

    operations = [
        migrations.AlterField(
            model_name="payment",
            name="provider",
            field=models.CharField(
                choices=[
                    ("click", "Click"),
                    ("payme", "Payme"),
                    ("uzum", "Uzum"),
                    ("alifpay", "Alifpay"),
                    ("uzum_nasiya", "Uzum Nasiya"),
                ],
                max_length=16,
                verbose_name="provayder",
            ),
        ),
    ]
