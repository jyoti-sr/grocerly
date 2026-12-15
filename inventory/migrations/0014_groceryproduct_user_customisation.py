from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def add_missing_grocery_product_columns(apps, schema_editor):
    """Support databases where an earlier draft added user_id in 0013."""
    GroceryProduct = apps.get_model("inventory", "GroceryProduct")
    app_label, model_name = settings.AUTH_USER_MODEL.split(".")
    User = apps.get_model(app_label, model_name)
    existing_columns = {
        column.name
        for column in schema_editor.connection.introspection.get_table_description(
            schema_editor.connection.cursor(),
            GroceryProduct._meta.db_table,
        )
    }
    if "user_id" not in existing_columns:
        field = models.ForeignKey(
            User,
            on_delete=django.db.models.deletion.CASCADE,
            null=True,
            blank=True,
        )
        field.set_attributes_from_name("user")
        schema_editor.add_field(GroceryProduct, field)
    if "source_product_id" not in existing_columns:
        field = models.ForeignKey(
            GroceryProduct,
            on_delete=django.db.models.deletion.CASCADE,
            null=True,
            blank=True,
            related_name="user_overrides",
        )
        field.set_attributes_from_name("source_product")
        schema_editor.add_field(GroceryProduct, field)


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0013_user_owned_data"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunPython(add_missing_grocery_product_columns)],
            state_operations=[
                migrations.AddField(
                    model_name="groceryproduct",
                    name="user",
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL),
                ),
                migrations.AddField(
                    model_name="groceryproduct",
                    name="source_product",
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name="user_overrides", to="inventory.groceryproduct"),
                ),
            ],
        ),
    ]
