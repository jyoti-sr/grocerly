
import logging
import secrets
import uuid
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db.models import F, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .forms import (
    ExpenseForm,
    GroceryProductForm,
    InventoryItemForm,
    RegisterForm,
    SetPasswordForm,
    ShoppingListItemForm,
    VerifyCodeForm,
)
from .models import (
    Category,
    EmailVerification,
    Expense,
    GroceryProduct,
    InventoryItem,
    ItemPrice,
    ShoppingListItem,
)

logger = logging.getLogger(__name__)

SHOPPING_UNIT_CHOICES = [
    ("pcs", "Pieces"),
    ("kg", "Kilograms"),
    ("g", "Grams"),
    ("grams", "Grams"),
    ("l", "Litres"),
    ("litres", "Litres"),
    ("ml", "Millilitres"),
    ("packet", "Packets"),
    ("packets", "Packets"),
    ("packs", "Packs"),
    ("bottle", "Bottles"),
    ("bottles", "Bottles"),
    ("box", "Boxes"),
]


def _mask_email(email):
    """Keep enough information for diagnostics without logging full addresses."""
    local, separator, domain = email.partition("@")
    if not separator:
        return "[invalid email]"
    return f"{local[:2]}***@{domain}"


@login_required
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


@login_required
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


@login_required
def delete_product(request, product_id):
    if request.method == "POST":
        item = InventoryItem.objects.get(id=product_id)
        item.delete()

    return redirect("dashboard")



@login_required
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


@login_required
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
            "shopping_items": shopping_items,
            "status_filter": status_filter,
            "grocery_products": grocery_products,
            "grocery_categories": grocery_categories,
        }
    )

@login_required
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


@login_required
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


@login_required
def delete_grocery_product(request, product_id):
    product = GroceryProduct.objects.get(id=product_id)

    if request.method == "POST":
        product.delete()
        messages.success(
            request,
            "Grocery product deleted successfully!"
        )

    return redirect("shopping_list")



@login_required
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

    if request.method == "POST" and "clear_shopping_list" in request.POST:
        deleted_count, _ = ShoppingListItem.objects.all().delete()
        messages.success(request, f"Cleared {deleted_count} shopping-list item(s).")
        return redirect("my_shopping_list")

    if request.method == "POST" and "toggle_calculator_id" in request.POST:
        item = get_object_or_404(
            ShoppingListItem, id=request.POST.get("toggle_calculator_id")
        )
        item.in_calculator = "calculator_selected" in request.POST
        item.save(update_fields=["in_calculator"])
        return redirect("my_shopping_list")

    if request.method == "POST" and "clear_calculator" in request.POST:
        ShoppingListItem.objects.filter(in_calculator=True).update(in_calculator=False)
        messages.success(request, "Calculator cleared. Your shopping list is unchanged.")
        return redirect("my_shopping_list")

    if request.method == "POST" and "save_as_bill" in request.POST:
        added_count = 0
        catalogue_added_count = 0
        invalid_count = 0
        valid_units = {value for value, _ in SHOPPING_UNIT_CHOICES}
        for item in ShoppingListItem.objects.filter(in_calculator=True):
            category_id = request.POST.get(f"category_{item.id}", "").strip()
            category = Category.objects.filter(id=category_id).first() if category_id else item.category
            if category is None:
                category = Category.objects.filter(name__iexact="Other").first()
                if category is None:
                    category = Category.objects.create(name="Other")
            raw_quantity = request.POST.get(f"quantity_{item.id}", "").strip()
            unit = request.POST.get(f"unit_{item.id}", "").strip()
            raw_expiry_date = request.POST.get(f"expiry_date_{item.id}", "").strip()
            try:
                quantity = Decimal(raw_quantity)
                if quantity < 0:
                    raise InvalidOperation
                expiry_date = (
                    date.fromisoformat(raw_expiry_date)
                    if raw_expiry_date else item.expiry_date or date.today()
                )
            except (InvalidOperation, ValueError):
                invalid_count += 1
                continue

            if unit not in valid_units:
                invalid_count += 1
                continue

            inventory_item = InventoryItem.objects.filter(
                name__iexact=item.name
            ).order_by("id").first()
            if inventory_item:
                inventory_item.quantity += quantity
                inventory_item.unit = unit
                if inventory_item.category.name.lower() == "other":
                    inventory_item.category = category
                if expiry_date:
                    inventory_item.expiry_date = expiry_date
                inventory_item.save(
                    update_fields=["quantity", "unit", "category", "expiry_date"]
                )
            else:
                InventoryItem.objects.create(
                    name=item.name,
                    category=category,
                    quantity=quantity,
                    unit=unit,
                    expiry_date=expiry_date,
                )

            if not GroceryProduct.objects.filter(name__iexact=item.name).exists():
                GroceryProduct.objects.create(
                    name=item.name,
                    category=category,
                    default_unit=unit,
                )
                catalogue_added_count += 1
            added_count += 1

        if added_count:
            messages.success(request, f"Saved {added_count} item(s) to inventory.")
        if catalogue_added_count:
            messages.success(
                request,
                f"Added {catalogue_added_count} new item(s) to the Grocery Catalogue."
            )
        if invalid_count:
            messages.error(request, "Some items were skipped because their quantity, unit, or expiry date was invalid.")
        return redirect("my_shopping_list")

    if request.method == "POST" and "delete_calculator_id" in request.POST:
        item = get_object_or_404(
            ShoppingListItem, id=request.POST.get("delete_calculator_id")
        )
        item.delete()
        messages.success(request, "Item removed from shopping list!")
        return redirect("my_shopping_list")

    # Save unit prices entered in the right-hand price calculator.
    if request.method == "POST" and "save_prices" in request.POST:
        saved_count = 0
        quantity_updated_count = 0
        valid_units = {value for value, _ in SHOPPING_UNIT_CHOICES}
        invalid_count = 0
        for item in ShoppingListItem.objects.filter(in_calculator=True):
            raw_price = request.POST.get(f"price_{item.id}", "").strip()
            raw_quantity = request.POST.get(f"quantity_{item.id}", "").strip()
            unit = request.POST.get(f"unit_{item.id}", "").strip()
            category_id = request.POST.get(f"category_{item.id}", "").strip()
            raw_expiry_date = request.POST.get(f"expiry_date_{item.id}", "").strip()
            try:
                quantity = Decimal(raw_quantity)
                if quantity < 0:
                    raise InvalidOperation
                expiry_date = date.fromisoformat(raw_expiry_date) if raw_expiry_date else None
            except (InvalidOperation, ValueError):
                invalid_count += 1
                continue

            changed_fields = []
            if item.quantity != quantity:
                item.quantity = quantity
                changed_fields.append("quantity")
            if unit in valid_units and item.unit != unit:
                item.unit = unit
                changed_fields.append("unit")
            category = Category.objects.filter(id=category_id).first() if category_id else None
            if item.category != category:
                item.category = category
                changed_fields.append("category")
            if item.expiry_date != expiry_date:
                item.expiry_date = expiry_date
                changed_fields.append("expiry_date")
            if changed_fields:
                item.save(update_fields=changed_fields)
                quantity_updated_count += 1

            if not raw_price:
                continue
            try:
                unit_price = Decimal(raw_price)
                if unit_price < 0:
                    raise InvalidOperation
            except InvalidOperation:
                invalid_count += 1
                continue

            ItemPrice.objects.update_or_create(
                normalized_name=item.name.strip().casefold(),
                defaults={"name": item.name.strip(), "unit_price": unit_price},
            )
            saved_count += 1

        if saved_count:
            messages.success(request, f"Saved {saved_count} item price(s).")
        if quantity_updated_count:
            messages.success(request, f"Updated {quantity_updated_count} item quantity(s).")
        if invalid_count:
            messages.error(request, "Some prices were invalid and were not saved.")
        return redirect("my_shopping_list")

    # Add an item directly from My Shopping List.
    if request.method == "POST":
        form = ShoppingListItemForm(request.POST)

        if form.is_valid():
            form.save()
            messages.success(request, "Item added to shopping list!")
            return redirect("my_shopping_list")
    else:
        form = ShoppingListItemForm()

    shopping_items = ShoppingListItem.objects.all()
    saved_prices = {
        price.normalized_name: price.unit_price
        for price in ItemPrice.objects.all()
    }
    for item in shopping_items:
        item.saved_unit_price = saved_prices.get(item.name.strip().casefold())
    calculator_items = [item for item in shopping_items if item.in_calculator]

    return render(
        request,
        "inventory/my_shopping_list.html",
        {
            "form": form,
            "shopping_items": shopping_items,
            "calculator_items": calculator_items,
            "unit_choices": SHOPPING_UNIT_CHOICES,
            "categories": Category.objects.all(),
        }
    )


@login_required
def expense_calculator(request):
    if request.method == "POST":
        form = ExpenseForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, "Expense saved successfully!")
            return redirect("expense_calculator")
    else:
        form = ExpenseForm()

    selected_month = request.GET.get("month", "")
    show_expenses = request.GET.get("show") == "1" or bool(selected_month)
    expenses = Expense.objects.none()

    if show_expenses:
        expenses = Expense.objects.all()
        if selected_month:
            try:
                year, month = (int(part) for part in selected_month.split("-"))
                expenses = expenses.filter(date__year=year, date__month=month)
            except (TypeError, ValueError):
                selected_month = ""

    total_amount = expenses.aggregate(total=Sum("amount"))["total"] if show_expenses else 0

    return render(
        request,
        "inventory/expense_calculator.html",
        {
            "form": form,
            "expenses": expenses,
            "selected_month": selected_month,
            "show_expenses": show_expenses,
            "total_amount": total_amount,
        },
    )


@login_required
def edit_expense(request, expense_id):
    expense = get_object_or_404(Expense, id=expense_id)

    if request.method == "POST":
        form = ExpenseForm(request.POST, instance=expense)
        if form.is_valid():
            form.save()
            messages.success(request, "Expense updated successfully!")
            return redirect("expense_calculator")
    else:
        form = ExpenseForm(instance=expense)

    return render(
        request,
        "inventory/edit_expense.html",
        {"form": form, "expense": expense},
    )


def _send_verification_email(request, verification):
    recipient = verification.user.email
    logger.info(
        "Sending verification email recipient=%s backend=%s host=%s port=%s "
        "smtp_username_configured=%s smtp_key_configured=%s sender=%s",
        _mask_email(recipient),
        settings.EMAIL_BACKEND,
        settings.EMAIL_HOST,
        settings.EMAIL_PORT,
        bool(settings.EMAIL_HOST_USER),
        bool(settings.EMAIL_HOST_PASSWORD),
        _mask_email(settings.DEFAULT_FROM_EMAIL),
    )
    try:
        sent_count = send_mail(
            "Verify your Grocerly account",
            (
                f"Your verification code is: {verification.code}\n\n"
                "Enter this code on the Grocerly verification page.\n\n"
                "This code expires in 24 hours."
            ),
            settings.DEFAULT_FROM_EMAIL,
            [recipient],
            fail_silently=False,
        )
    except Exception:
        logger.exception(
            "Verification email failed recipient=%s", _mask_email(recipient)
        )
        raise

    if sent_count == 1:
        logger.info("Verification email accepted by backend recipient=%s", _mask_email(recipient))
    else:
        logger.warning(
            "Verification email was not accepted by backend recipient=%s sent_count=%s",
            _mask_email(recipient),
            sent_count,
        )


def register(request):
    if request.user.is_authenticated:
        return redirect("dashboard")

    if request.method == "POST":
        form = RegisterForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"].lower()
            logger.info("Registration requested email=%s", _mask_email(email))
            User = get_user_model()
            user = User.objects.filter(email__iexact=email).first()

            if user and user.is_active:
                logger.warning("Registration rejected because account exists email=%s", _mask_email(email))
                form.add_error("email", "An account with this email already exists.")
            else:
                if user is None:
                    user = User.objects.create_user(
                        username=email,
                        email=email,
                        is_active=False,
                    )
                    user.set_unusable_password()
                    user.save(update_fields=["password"])
                else:
                    user.username = email
                    user.email = email
                    user.set_unusable_password()
                    user.is_active = False
                    user.save()

                verification, _ = EmailVerification.objects.update_or_create(
                    user=user,
                    defaults={
                        "token": uuid.uuid4(),
                        "code": f"{secrets.randbelow(1_000_000):06d}",
                        "expires_at": timezone.now() + timedelta(hours=24),
                    },
                )

                _send_verification_email(request, verification)
                logger.info("Verification code generated and email submitted email=%s", _mask_email(email))
                request.session["verification_email"] = email
                messages.success(request, "Check your email for a verification code.")
                return redirect("verify_email_code")
    else:
        form = RegisterForm()

    return render(request, "inventory/register.html", {"form": form})


def _confirm_verified_email(verification):
    if verification.expires_at < timezone.now():
        return False
    user = verification.user
    verification.delete()
    return user


def verify_email_code(request):
    email = request.session.get("verification_email")
    if not email:
        messages.error(request, "Start registration again to receive a verification code.")
        return redirect("register")

    if request.method == "POST":
        form = VerifyCodeForm(request.POST)
        if form.is_valid():
            verification = EmailVerification.objects.filter(
                user__email__iexact=email,
                code=form.cleaned_data["code"],
            ).select_related("user").first()
            user = _confirm_verified_email(verification) if verification else False
            if user:
                logger.info("Email verification code accepted email=%s", _mask_email(email))
                request.session["verified_registration_user_id"] = user.id
                messages.success(request, "Email verified. Create a password to finish your account.")
                return redirect("set_password")
            form.add_error("code", "This code is invalid or has expired.")
            logger.warning("Email verification code rejected email=%s", _mask_email(email))
    else:
        form = VerifyCodeForm()
    return render(request, "inventory/verify_email.html", {"form": form})


def set_password(request):
    user_id = request.session.get("verified_registration_user_id")
    User = get_user_model()
    user = User.objects.filter(id=user_id, is_active=False).first()
    if user is None:
        messages.error(request, "Verify your email before creating a password.")
        return redirect("register")

    if request.method == "POST":
        form = SetPasswordForm(request.POST)
        if form.is_valid():
            user.set_password(form.cleaned_data["password"])
            user.is_active = True
            user.save(update_fields=["password", "is_active"])
            request.session.pop("verified_registration_user_id", None)
            request.session.pop("verification_email", None)
            messages.success(request, "Account created. You can now log in.")
            logger.info("Account activated after password creation user_id=%s", user.id)
            return redirect("login")
    else:
        form = SetPasswordForm()
    return render(request, "inventory/set_password.html", {"form": form})


def login_view(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.get_user())
        return redirect(request.GET.get("next") or "dashboard")
    return render(request, "inventory/login.html", {"form": form})


def logout_view(request):
    logout(request)
    return redirect("login")

