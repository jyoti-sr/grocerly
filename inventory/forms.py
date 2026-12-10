
from django import forms

from .models import InventoryItem, ShoppingListItem, GroceryProduct


class InventoryItemForm(forms.ModelForm):
    class Meta:
        model = InventoryItem
        fields = [
            "name",
            "category",
            "quantity",
            "unit",
            "minimum_quantity",
            "expiry_date",
        ]

        widgets = {
            "expiry_date": forms.DateInput(
                attrs={"type": "date"}
            ),
        }

class ShoppingListItemForm(forms.ModelForm):
    class Meta:
        model = ShoppingListItem
        fields = ["name", "quantity", "unit"]


class GroceryProductForm(forms.ModelForm):
    class Meta:
        model = GroceryProduct
        fields = [
            "name",
            "category",
            "default_unit",
        ]

        widgets = {
            "name": forms.TextInput(attrs={
                "placeholder": "Enter grocery product name"
            }),
        }