# Generated for Parallel Programming Course Project 2026 requirement 7.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("store", "0003_dailyreport"),
    ]

    operations = [
        migrations.AddField(
            model_name="product",
            name="version",
            field=models.PositiveIntegerField(default=0),
        ),
    ]
