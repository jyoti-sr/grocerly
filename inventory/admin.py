
from django.contrib import admin
from .models import Category, Expense, InventoryItem, ItemPrice, ShoppingListItem, GroceryProduct


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "created_at")
    search_fields = ("name",)
    ordering = ("name",)


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "user",
        "category",
        "quantity",
        "unit",
        "minimum_quantity",
        "stock_status",
        "expiry_date",
    )

    list_filter = ("category", "unit")
    search_fields = ("name",)
    ordering = ("name",)
    list_per_page = 25

    @admin.display(description="Stock Status")
    def stock_status(self, obj):
        return obj.status

@admin.register(ShoppingListItem)
class ShoppingListItemAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "user",
        "quantity",
        "unit",
        "is_completed",
        "created_at",
    )

    list_filter = ("is_completed",)
    search_fields = ("name",)

@admin.register(GroceryProduct)
class GroceryProductAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "user",
        "category",
        "default_unit",
        "is_active",
    )

    list_filter = ("category", "is_active")
    search_fields = ("name",)
    list_per_page = 50


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ("date", "shop_name", "amount", "user")
    list_filter = ("date",)
    search_fields = ("shop_name",)


@admin.register(ItemPrice)
class ItemPriceAdmin(admin.ModelAdmin):
    list_display = ("name", "unit_price", "user", "updated_at")
    search_fields = ("name",)
