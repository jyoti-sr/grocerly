import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("inventory", "0011_savedbill")]

    operations = [
        migrations.AlterField(
            model_name="savedbill",
            name="expense",
            field=models.OneToOneField(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="saved_bill",
                to="inventory.expense",
            ),
        ),
    ]
