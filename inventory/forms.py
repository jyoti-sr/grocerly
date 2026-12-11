
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import Expense, GroceryProduct, InventoryItem, ShoppingListItem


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


class ExpenseForm(forms.ModelForm):
    class Meta:
        model = Expense
        fields = ["date", "shop_name", "amount"]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}),
            "shop_name": forms.TextInput(attrs={"placeholder": "Shop name"}),
            "amount": forms.NumberInput(attrs={"placeholder": "Amount", "step": "0.01", "min": "0"}),
        }


class RegisterForm(forms.Form):
    email = forms.EmailField()


class SetPasswordForm(forms.Form):
    password = forms.CharField(widget=forms.PasswordInput)
    confirm_password = forms.CharField(widget=forms.PasswordInput)

    def clean_password(self):
        password = self.cleaned_data["password"]
        validate_password(password)
        return password

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("password") != cleaned_data.get("confirm_password"):
            raise ValidationError("The passwords do not match.")
        return cleaned_data


class VerifyCodeForm(forms.Form):
    code = forms.CharField(min_length=6, max_length=6)
