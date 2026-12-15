
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import Category, Expense, GroceryProduct, InventoryItem, ShoppingListItem


class InventoryItemForm(forms.ModelForm):
    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.all()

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

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        categories = Category.objects.all()
        self.fields["category"].choices = [
            ("", "Select a category"),
            ("__new_category__", "+ Add a new category"),
            *[(str(category.id), category.name) for category in categories],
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
    STORE_CHOICES = (
        ("Lidl", "Lidl"),
        ("Dunnes", "Dunnes"),
        ("Spice Bazaar", "Spice Bazaar"),
    )

    shop_name = forms.ChoiceField(
        label="Store name",
        choices=(),
    )
    new_store_name = forms.CharField(
        required=False,
        label="Add new store",
        widget=forms.TextInput(attrs={"placeholder": "Enter store name"}),
    )

    class Meta:
        model = Expense
        fields = ["date", "shop_name", "amount"]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}),
            "amount": forms.NumberInput(attrs={"placeholder": "Amount", "step": "0.01", "min": "0"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        saved_store_names = []
        seen_store_names = {name.casefold() for name, _ in self.STORE_CHOICES}
        for store_name in Expense.objects.filter(user=user).order_by("shop_name").values_list("shop_name", flat=True).distinct():
            cleaned_name = store_name.strip()
            if cleaned_name and cleaned_name.casefold() not in seen_store_names:
                saved_store_names.append((cleaned_name, cleaned_name))
                seen_store_names.add(cleaned_name.casefold())

        choices = [
            ("", "Select a store"),
            *self.STORE_CHOICES,
            *saved_store_names,
            ("__new_store__", "+ Add new Store"),
        ]
        existing_store = self.instance.shop_name if self.instance and self.instance.pk else ""
        if existing_store and existing_store not in {value for value, _ in choices}:
            choices.insert(-1, (existing_store, existing_store))
        self.fields["shop_name"].choices = choices
        self.order_fields(["date", "shop_name", "new_store_name", "amount"])

    def clean(self):
        cleaned_data = super().clean()
        selected_store = cleaned_data.get("shop_name")
        new_store = cleaned_data.get("new_store_name", "").strip()
        if selected_store == "__new_store__":
            if not new_store:
                self.add_error("new_store_name", "Enter the new store name.")
            else:
                known_stores = {
                    value.casefold(): value
                    for value, _ in self.fields["shop_name"].choices
                    if value and value != "__new_store__"
                }
                cleaned_data["shop_name"] = known_stores.get(new_store.casefold(), new_store)
        elif not selected_store:
            self.add_error("shop_name", "Select a store or add a new one.")
        return cleaned_data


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


class PasswordResetRequestForm(forms.Form):
    email = forms.EmailField()


class PasswordResetCodeForm(forms.Form):
    code = forms.CharField(min_length=6, max_length=6)
