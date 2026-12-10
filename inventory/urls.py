
from django.urls import path
from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("add/", views.add_product, name="add_product"),
    path("edit/<int:product_id>/", views.edit_product, name="edit_product"),
    path("delete/<int:product_id>/", views.delete_product, name="delete_product"),
    path("grocery-catalogue/", views.shopping_list, name="shopping_list"),

    path("grocery-products/add/", views.add_grocery_product, name="add_grocery_product"),
    path("grocery-products/edit/<int:product_id>/", views.edit_grocery_product, name="edit_grocery_product"),
    path("grocery-products/delete/<int:product_id>/", views.delete_grocery_product, name="delete_grocery_product"),
    path("my-shopping-list/", views.my_shopping_list, name="my_shopping_list"),
]
