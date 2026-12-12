
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import Category, Expense, GroceryProduct, InventoryItem, ShoppingListItem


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
    category = forms.ChoiceField(required=False, choices=())
    new_category_name = forms.CharField(
        required=False,
        label="Add your own category",
        widget=forms.TextInput(attrs={"placeholder": "e.g. Skincare"}),
    )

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

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].choices = [
            ("", "Select a category"),
            ("__new_category__", "+ Add a new category"),
            *[(str(category.id), category.name) for category in Category.objects.all()],
        ]
        self.order_fields(["name", "category", "new_category_name", "default_unit"])

    def clean_category(self):
        category_id = self.cleaned_data["category"]
        if not category_id or category_id == "__new_category__":
            return None
        try:
            return Category.objects.get(id=category_id)
        except Category.DoesNotExist:
            raise ValidationError("Please select a valid category.")

    def clean(self):
        cleaned_data = super().clean()
        category_choice = self.data.get("category", "")
        new_category_name = cleaned_data.get("new_category_name", "").strip()
        if category_choice == "__new_category__" and not new_category_name:
            self.add_error("new_category_name", "Enter the new category name.")
        elif not cleaned_data.get("category") and not new_category_name:
            self.add_error("category", "Select an existing category or choose to add a new one.")
        return cleaned_data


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
