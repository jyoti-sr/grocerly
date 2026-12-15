from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Category, GroceryProduct, InventoryItem, ShoppingListItem


class SaveShoppingBillTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="shopper",
            password="test-password",
        )
        self.client.force_login(self.user)

    def test_saving_uncategorised_item_merges_other_and_existing_category_rows(self):
        other = Category.objects.create(name="Other")
        produce = Category.objects.create(name="Produce")
        InventoryItem.objects.create(
            name="Apples", category=produce, quantity=Decimal("2"), unit="pcs"
        )
        InventoryItem.objects.create(
            name="Apples", category=other, quantity=Decimal("3"), unit="pcs"
        )
        shopping_item = ShoppingListItem.objects.create(
            name="Apples", quantity=Decimal("4"), unit="packs", in_calculator=True
        )

        response = self.client.post(
            reverse("my_shopping_list"),
            {
                "save_as_bill": "1",
                "shop_name": "Tesco",
                f"price_{shopping_item.id}": "1.50",
                f"quantity_{shopping_item.id}": "4",
                f"unit_{shopping_item.id}": "packs",
                f"expiry_date_{shopping_item.id}": "",
            },
        )

        self.assertRedirects(response, reverse("my_shopping_list"))
        apples = InventoryItem.objects.get(name="Apples")
        self.assertEqual(InventoryItem.objects.filter(name="Apples").count(), 1)
        self.assertEqual(apples.category, produce)
        self.assertEqual(apples.quantity, Decimal("9"))
        self.assertEqual(apples.unit, "packs")
        shopping_item.refresh_from_db()
        self.assertFalse(shopping_item.in_calculator)
        response = self.client.get(reverse("my_shopping_list"))
        self.assertIn("Tesco", response.context["shop_names"])

    def test_catalogue_duplicate_name_reports_the_existing_category(self):
        fruit = Category.objects.create(name="Fruit")
        vegetables = Category.objects.create(name="Vegetables")
        GroceryProduct.objects.create(name="Oranges", category=fruit, default_unit="pcs")

        response = self.client.post(
            reverse("add_grocery_product"),
            {
                "name": "Oranges",
                "category": str(vegetables.id),
                "new_category_name": "",
                "default_unit": "pcs",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This product already exists in the Fruit category.")
        self.assertEqual(GroceryProduct.objects.filter(name__iexact="Oranges").count(), 1)
