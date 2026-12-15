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
            user=self.user, name="Apples", category=produce, quantity=Decimal("2"), unit="pcs"
        )
        InventoryItem.objects.create(
            user=self.user, name="Apples", category=other, quantity=Decimal("3"), unit="pcs"
        )
        shopping_item = ShoppingListItem.objects.create(
            user=self.user, name="Apples", quantity=Decimal("4"), unit="packs", in_calculator=True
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
        apples = InventoryItem.objects.get(user=self.user, name="Apples")
        self.assertEqual(InventoryItem.objects.filter(user=self.user, name="Apples").count(), 1)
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

    def test_dashboard_does_not_expose_another_users_inventory(self):
        other_user = get_user_model().objects.create_user(
            username="other-shopper",
            password="test-password",
        )
        own_category = Category.objects.create(name="Own")
        other_category = Category.objects.create(name="Private")
        InventoryItem.objects.create(
            user=self.user, name="Visible Apples", category=own_category, quantity=1
        )
        other_item = InventoryItem.objects.create(
            user=other_user, name="Hidden Bananas", category=other_category, quantity=1
        )

        response = self.client.get(reverse("dashboard"))

        self.assertContains(response, "Visible Apples")
        self.assertNotContains(response, "Hidden Bananas")
        response = self.client.get(reverse("edit_product", args=[other_item.id]))
        self.assertEqual(response.status_code, 404)

    def test_hiding_a_starter_catalogue_product_is_private_to_the_user(self):
        other_user = get_user_model().objects.create_user(
            username="catalogue-user",
            password="test-password",
        )
        category = Category.objects.create(name="Starter")
        starter_product = GroceryProduct.objects.create(
            name="Starter Oranges", category=category, default_unit="pcs"
        )

        response = self.client.post(reverse("delete_grocery_product", args=[starter_product.id]))
        self.assertRedirects(response, reverse("shopping_list"))
        self.assertFalse(
            GroceryProduct.objects.filter(user=self.user, source_product=starter_product, is_active=True).exists()
        )

        other_client = self.client_class()
        other_client.force_login(other_user)
        response = other_client.get(reverse("shopping_list"))
        self.assertContains(response, "Starter Oranges")
