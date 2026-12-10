
from django.core.management.base import BaseCommand
from inventory.models import Category, GroceryProduct


GROCERY_CATALOGUE = {
    "Fruits": [
        "Apples", "Bananas", "Oranges", "Grapes", "Strawberries",
        "Blueberries", "Lemons", "Limes", "Pears", "Avocados",
        "Mangoes", "Pineapples", "Watermelons",
    ],
    "Vegetables": [
        "Potatoes", "Onions", "Carrots", "Tomatoes", "Broccoli",
        "Spinach", "Lettuce", "Cucumber", "Bell Peppers", "Garlic",
        "Mushrooms", "Courgettes", "Cauliflower", "Sweet Potatoes",
    ],
    "Dairy": [
        "Milk", "Butter", "Cheese", "Yogurt", "Cream", "Sour Cream",
    ],
    "Bakery": [
        "Bread", "Bagels", "Croissants", "Wraps", "Burger Buns",
        "Pitta Bread",
    ],
    "Beverages": [
        "Water", "Orange Juice", "Apple Juice", "Coffee", "Tea",
        "Soft Drinks",
    ],
    "Frozen": [
        "Frozen Peas", "Frozen Mixed Vegetables", "Frozen Chips",
        "Ice Cream", "Frozen Berries",
    ],
    "Pantry": [
        "Rice", "Pasta", "Flour", "Sugar", "Salt", "Black Pepper",
        "Cooking Oil", "Olive Oil", "Canned Tomatoes", "Baked Beans",
        "Lentils", "Chickpeas", "Cereal", "Oats", "Peanut Butter",
    ],
    "Household": [
        "Dish Soap", "Laundry Detergent", "Kitchen Roll",
        "Toilet Paper", "Bin Bags", "Cleaning Spray",
    ],
}


class Command(BaseCommand):
    help = "Add the vegetarian-friendly grocery catalogue"

    def handle(self, *args, **options):
        created_count = 0

        for category_name, products in GROCERY_CATALOGUE.items():
            category, _ = Category.objects.get_or_create(
                name=category_name
            )

            for product_name in products:
                _, created = GroceryProduct.objects.get_or_create(
                    name=product_name,
                    category=category,
                    defaults={"default_unit": "pcs"},
                )

                if created:
                    created_count += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Catalogue ready. Added {created_count} new products."
            )
        )
