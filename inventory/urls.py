
from django.urls import path
from . import views

urlpatterns = [
    path("register/", views.register, name="register"),
    path("login/", views.login_view, name="login"),
    path("forgot-password/", views.forgot_password, name="forgot_password"),
    path("forgot-password/verify/", views.verify_password_reset_code, name="verify_password_reset_code"),
    path("forgot-password/reset/", views.reset_password, name="reset_password"),
    path("logout/", views.logout_view, name="logout"),
    path("verify-email/", views.verify_email_code, name="verify_email_code"),
    path("set-password/", views.set_password, name="set_password"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("inventory/", views.inventory_list, name="inventory_list"),
    path("add/", views.add_product, name="add_product"),
    path("edit/<int:product_id>/", views.edit_product, name="edit_product"),
    path("delete/<int:product_id>/", views.delete_product, name="delete_product"),
    path("grocery-catalogue/", views.shopping_list, name="shopping_list"),

    path("grocery-products/add/", views.add_grocery_product, name="add_grocery_product"),
    path("grocery-products/category/<int:category_id>/bulk-add/", views.bulk_add_grocery_products, name="bulk_add_grocery_products"),
    path("grocery-products/edit/<int:product_id>/", views.edit_grocery_product, name="edit_grocery_product"),
    path("grocery-products/delete/<int:product_id>/", views.delete_grocery_product, name="delete_grocery_product"),
    path("my-shopping-list/", views.my_shopping_list, name="my_shopping_list"),
    path("expenses/", views.expense_calculator, name="expense_calculator"),
    path("expenses/export/", views.export_expenses_excel, name="export_expenses_excel"),
    path("expenses/<int:expense_id>/edit/", views.edit_expense, name="edit_expense"),
    path("medicine-finder/", views.medicine_finder, name="medicine_finder"),
    path("compare/", views.compare_prices, name="compare_prices"),
    path("lidl-offers/", views.lidl_offers, name="lidl_offers"),
]
