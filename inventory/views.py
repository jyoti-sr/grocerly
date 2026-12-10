
from django.core.paginator import Paginator
from django.shortcuts import redirect, render

from .forms import InventoryItemForm, ShoppingListItemForm, GroceryProductForm
from .models import Category, InventoryItem, ShoppingListItem, GroceryProduct
from django.contrib import messages
from django.db.models import F


def dashboard(request):
    search_query = request.GET.get("search", "")
    category_id = request.GET.get("category", "")

    # Get all inventory items first
    all_items = InventoryItem.objects.select_related("category").all()

    # Apply search and category filters
    items = all_items

    if search_query:
        items = items.filter(name__icontains=search_query)

    if category_id:
        items = items.filter(category_id=category_id)

    status_filter = request.GET.get("status", "")

    if status_filter == "low":
        items = items.filter(
            quantity__gt=0,
            quantity__lte=F("minimum_quantity")
        )
    
    if status_filter == "out":
        items = items.filter(quantity__lte=0)

    categories = Category.objects.all()
    paginator = Paginator(items, 50)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    # Get shopping list items for the dashboard
    shopping_items = ShoppingListItem.objects.all()

    # Calculate dashboard statistics using all products
    total_products = all_items.count()
    in_stock = sum(1 for item in all_items if item.status == "In Stock")
    low_stock = sum(1 for item in all_items if item.status == "Low Stock")
    out_of_stock = sum(1 for item in all_items if item.status == "Out of Stock")

    context = {
        "items": page_obj,
        "page_obj": page_obj,
        "categories": categories,
        "search_query": search_query,
        "selected_category": category_id,
        "total_products": total_products,
        "in_stock": in_stock,
        "low_stock": low_stock,
        "out_of_stock": out_of_stock,
        "shopping_items": shopping_items,
    }

    return render(request, "inventory/dashboard.html", context)


def add_product(request):
    if request.method == "POST":
        form = InventoryItemForm(request.POST)

        if form.is_valid():
            form.save()
            messages.success(request, "Product added successfully!")
            return redirect("dashboard")
    else:
        form = InventoryItemForm()

    return render(request, "inventory/add_product.html", {"form": form})


def delete_product(request, product_id):
    if request.method == "POST":
        item = InventoryItem.objects.get(id=product_id)
        item.delete()

    return redirect("dashboard")



def edit_product(request, product_id):
    item = InventoryItem.objects.get(id=product_id)

    if request.method == "POST":
        form = InventoryItemForm(request.POST, instance=item)

        if form.is_valid():
            form.save()
            messages.success(request, "Product updated successfully!")
            return redirect("dashboard")
    else:
        form = InventoryItemForm(instance=item)

    return render(
        request,
        "inventory/edit_product.html",
        {"form": form, "item": item}
    )


def shopping_list(request):
    # Add selected catalogue products to the shopping list
    if request.method == "POST" and "add_selected" in request.POST:
        selected_ids = request.POST.getlist("selected_products")

        selected_products = GroceryProduct.objects.filter(
            id__in=selected_ids,
            is_active=True
        )

        existing_names = {
            name.lower()
            for name in ShoppingListItem.objects.values_list(
                "name", flat=True
            )
        }

        added_count = 0

        for product in selected_products:
            if product.name.lower() not in existing_names:
                ShoppingListItem.objects.create(
                    name=product.name,
                    quantity=1,
                    unit=product.default_unit
                )
                existing_names.add(product.name.lower())
                added_count += 1

        if added_count:
            messages.success(
                request,
                f"{added_count} product(s) added to your shopping list!"
            )
        else:
            messages.info(
                request,
                "No new products added. They may already be on your list."
            )

        return redirect("shopping_list")

    # Mark an item as complete or undo completion
    if request.method == "POST" and "complete_id" in request.POST:
        item = ShoppingListItem.objects.get(
            id=request.POST.get("complete_id")
        )
        item.is_completed = not item.is_completed
        item.save()
        return redirect("shopping_list")

    # Delete an item
    if request.method == "POST" and "delete_id" in request.POST:
        item = ShoppingListItem.objects.get(
            id=request.POST.get("delete_id")
        )
        item.delete()
        messages.success(request, "Item removed from shopping list!")
        return redirect("shopping_list")

    # Add a new item
    if request.method == "POST":
        form = ShoppingListItemForm(request.POST)

        if form.is_valid():
            form.save()
            messages.success(request, "Item added to shopping list!")
            return redirect("shopping_list")
    else:
        form = ShoppingListItemForm()

    status_filter = request.GET.get("status", "all")
    shopping_items = ShoppingListItem.objects.all()

    if status_filter == "pending":
        shopping_items = shopping_items.filter(is_completed=False)
    elif status_filter == "completed":
        shopping_items = shopping_items.filter(is_completed=True)

    # Load available grocery products
    grocery_products = GroceryProduct.objects.filter(
        is_active=True
    ).select_related("category")

    # Load categories that contain available grocery products
    grocery_categories = Category.objects.filter(
        grocery_products__is_active=True
    ).distinct()

    return render(
        request,
        "inventory/grocery_catalogue.html",
        {
            "form": form,
            "shopping_items": shopping_items,
            "status_filter": status_filter,
            "grocery_products": grocery_products,
            "grocery_categories": grocery_categories,
        }
    )

def add_grocery_product(request):
    if request.method == "POST":
        form = GroceryProductForm(request.POST)

        if form.is_valid():
            form.save()
            messages.success(
                request,
                "Grocery product added successfully!"
            )
            return redirect("shopping_list")
    else:
        form = GroceryProductForm()

    return render(
        request,
        "inventory/add_grocery_product.html",
        {"form": form}
    )


def edit_grocery_product(request, product_id):
    product = GroceryProduct.objects.get(id=product_id)

    if request.method == "POST":
        form = GroceryProductForm(request.POST, instance=product)

        if form.is_valid():
            form.save()
            messages.success(
                request,
                "Grocery product updated successfully!"
            )
            return redirect("shopping_list")
    else:
        form = GroceryProductForm(instance=product)

    return render(
        request,
        "inventory/edit_grocery_product.html",
        {
            "form": form,
            "product": product,
        }
    )


def delete_grocery_product(request, product_id):
    product = GroceryProduct.objects.get(id=product_id)

    if request.method == "POST":
        product.delete()
        messages.success(
            request,
            "Grocery product deleted successfully!"
        )

    return redirect("shopping_list")



def my_shopping_list(request):
    # Mark an item as complete or undo completion
    if request.method == "POST" and "complete_id" in request.POST:
        item = ShoppingListItem.objects.get(
            id=request.POST.get("complete_id")
        )
        item.is_completed = not item.is_completed
        item.save()
        return redirect("my_shopping_list")

    # Delete an item
    if request.method == "POST" and "delete_id" in request.POST:
        item = ShoppingListItem.objects.get(
            id=request.POST.get("delete_id")
        )
        item.delete()
        messages.success(request, "Item removed from shopping list!")
        return redirect("my_shopping_list")

    shopping_items = ShoppingListItem.objects.all()

    return render(
        request,
        "inventory/my_shopping_list.html",
        {
            "shopping_items": shopping_items,
        }
    )

