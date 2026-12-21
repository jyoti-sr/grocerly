
import logging
import json
import re
import secrets
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from html import unescape
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, unquote, urljoin
from urllib.request import Request, urlopen

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import F, Q, Sum
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from .forms import (
    ExpenseForm,
    GroceryProductForm,
    InventoryItemForm,
    PasswordResetCodeForm,
    PasswordResetRequestForm,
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
    PasswordResetCode,
    SavedBill,
    ShoppingListItem,
)
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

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

DESI_GROCERY_CATALOGUE_URL = "https://desigrocery.ie/category/all?location=2"
DESI_GROCERY_PRODUCTS_URL = "https://api.desigrocery.ie/api/store/products/?location=2"
ASIAN_GROCERY_STORE_URL = "https://asiangrocery.store.link/"
LIDL_IRELAND_OFFERS_URL = "https://www.lidl.ie/c/c1048"

# Ireland-only retailers. Delivery policies change often, so an unknown
# threshold is deliberately shown as "Check retailer" instead of guessed.
MEDICINE_RETAILERS = (
    {"name": "HP Nutrition", "search_url": "https://www.hpnutrition.ie/index.php?route=product/search&search={query}", "delivery": "Yes", "store_type": "Online + store", "free_delivery": "€90", "irish": True},
    {"name": "McCauley Pharmacy", "search_url": "https://www.mccauley.ie/catalogsearch/result/?q={query}", "delivery": "Yes", "store_type": "Online + stores", "free_delivery": "Check retailer", "irish": True},
    {"name": "Discount Supplements Ireland", "search_url": "https://www.discountsupplements.ie/search?search={query}", "delivery": "Yes", "store_type": "Online store", "free_delivery": "€75", "irish": True},
    {"name": "Chemist Warehouse Ireland", "search_url": "https://www.chemistwarehouse.ie/", "delivery": "No — store only", "store_type": "Offline stores", "free_delivery": "Not applicable", "irish": True, "searchable": False},
)

# One search term can have several legitimate spellings or descriptions.  Keep
# this list small and explicit so unrelated products are never pulled in.
SEARCH_SYNONYM_GROUPS = (
    ("atta", "aata", "ata", "aatta", "wheat flour", "whole wheat flour", "chakki atta", "आटा"),
    ("poha", "flattened rice", "aval", "powa"),
    ("sooji", "rava", "semolina"),
    ("chickpea", "chickpeas"),
    ("dhania", "coriander", "cilantro"),
    ("curd", "yogurt", "yoghurt"),
    ("chana", "kaala chana"),
    ("lentil", "daal"),
    ("fennel seeds", "saunf", "sounf", "Fennel /saunf"),
)

# Medicine Finder uses its own medically equivalent search terms. These stay
# separate from grocery synonyms, and only expand a product-name search; they
# never make a clinical recommendation or replace pharmacist advice.
MEDICINE_SYNONYM_GROUPS = (
    ("paracetamol", "acetaminophen"),
    ("ibuprofen", "nurofen"),
    ("cetirizine", "zyrtec"),
    ("loratadine", "clarityn"),
    ("omeprazole", "losec"),
    ("vitamin d", "vitamin d3", "cholecalciferol"),
    ("oral rehydration salts", "ors", "dioralyte"),
)
ATTA_NON_FLOUR_TERMS = {
    "maggi", "masala", "noodle", "noodles", "snack", "chips", "biscuit", "biscuits",
    # These are different flour types, not the wheat Atta a customer expects.
    "makka", "maize", "corn", "kuttu", "buckwheat", "ragi", "jowar", "bajra", "besan",
}


def _normalize_for_search(value):
    """Normalise spelling such as atta/aata without matching partial words."""
    return re.sub(r"(.)\1+", r"\1", value.casefold())


def _search_tokens(value):
    return [_normalize_for_search(term) for term in re.findall(r"[\w]+", value)]


def _query_variants(query, synonym_groups=SEARCH_SYNONYM_GROUPS):
    """Return the entered phrase plus its known synonym phrases."""
    query_tokens = _search_tokens(query)
    query_key = " ".join(query_tokens)
    variants = [query_tokens]
    for group in synonym_groups:
        normalised_group = [" ".join(_search_tokens(term)) for term in group]
        if query_key in normalised_group:
            variants.extend(_search_tokens(term) for term in group)
            break
    return variants


def _product_category_labels(product_name):
    """Add safe internal labels for retailer names which omit the usual word."""
    name = _normalize_for_search(product_name)
    labels = []
    if ("chakki" in name and "flour" in name) or "whole wheat" in name or "wheat flour" in name:
        labels.append("atta")
    return labels


def _fuzzy_token_match(query_token, product_tokens):
    """Accept only a very close single-word typo, never partial-word matches."""
    # Short terms are too easy to confuse with part of a brand name: for
    # example, normalised "atta" becomes "ata", which must not match Tata.
    # Known short spelling variants are handled by SEARCH_SYNONYM_GROUPS.
    if len(query_token) < 5:
        return False
    return any(
        candidate.rstrip("s") == query_token.rstrip("s")
        or (
            abs(len(query_token) - len(candidate)) <= 1
            and SequenceMatcher(None, query_token, candidate).ratio() >= 0.80
        )
        for candidate in product_tokens
    )


def _product_matches_search(product_name, query, synonym_groups=SEARCH_SYNONYM_GROUPS):
    query_variants = _query_variants(query, synonym_groups)
    if not query_variants or not query_variants[0]:
        return False

    product_tokens = _search_tokens(product_name) + _product_category_labels(product_name)
    atta_query_terms = {"atta", "aata", "ata", "aatta", "आटा"}
    if any(term in atta_query_terms for term in query_variants[0]) and any(
        term in ATTA_NON_FLOUR_TERMS for term in product_tokens
    ):
        return False
    for search_terms in query_variants:
        if all(term in product_tokens for term in search_terms):
            return True

    # Every word must match exactly or be a close typo. This keeps multi-word
    # searches useful (for example, "bsmati rice") without returning unrelated
    # products that only match one word.
    entered_terms = query_variants[0]
    return all(
        term in product_tokens or _fuzzy_token_match(term, product_tokens)
        for term in entered_terms
    )


def _medicine_matches_search(product_name, query):
    """Match medicine names with safe medicine synonyms and close typos."""
    return _product_matches_search(product_name, query, MEDICINE_SYNONYM_GROUPS)


def _medicine_comparison_key(product_name):
    """Match the same medicine across retailers without mixing strengths/packs."""
    value = _normalize_for_search(product_name)
    value = value.replace("&", " and ").replace("+", " plus ")
    value = re.sub(r"\b(tab|tabs|tablet)\b", "tablets", value)
    value = re.sub(r"\b(cap|caps|capsule)\b", "capsules", value)
    value = re.sub(r"(\d+)\s+(iu|mg|mcg|g|ml)\b", r"\1\2", value)
    value = re.sub(r"[^\w]+", " ", value)
    return " ".join(token for token in value.split() if token not in {"the", "for", "with"})


def _build_medicine_comparison_rows(listings, store_names):
    grouped = {}
    for listing in listings:
        key = _medicine_comparison_key(listing["name"])
        group = grouped.setdefault(key, {"name": listing["name"], "by_store": {}})
        existing = group["by_store"].get(listing["store"])
        if existing is None or listing["price"] < existing["price"]:
            group["by_store"][listing["store"]] = listing

    rows = []
    for group in grouped.values():
        cells = [group["by_store"].get(store_name) for store_name in store_names]
        priced_cells = [item for item in cells if item is not None]
        if priced_cells:
            min(priced_cells, key=lambda item: item["price"])["is_group_lowest"] = True
        rows.append({
            "name": group["name"],
            "cells": cells,
            "store_cards": [
                {"store_name": store_name, "listing": group["by_store"].get(store_name)}
                for store_name in store_names
            ],
        })
    return sorted(rows, key=lambda row: row["name"].casefold())


def _fetch_public_page(url):
    request = Request(
        url,
        headers={
            "User-Agent": "Grocerly price comparison/1.0",
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    with urlopen(request, timeout=15) as response:
        return response.read().decode("utf-8", errors="replace")


def _get_desi_grocery_catalogue():
    """Fetch Desi Grocery's public product API at most once every 10 minutes."""
    cached_products = cache.get("desi_grocery_products_v1")
    if cached_products is not None:
        return cached_products

    request = Request(
        DESI_GROCERY_PRODUCTS_URL,
        headers={
            "User-Agent": "Grocerly price comparison/1.0",
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=15) as response:
        products = json.loads(response.read().decode("utf-8"))
    cache.set("desi_grocery_products_v1", products, 600)
    return products


def _find_desi_grocery_prices(product_name):
    products = _get_desi_grocery_catalogue()
    matches = []
    for product in products:
        product_name_value = product.get("name", "")
        if not _product_matches_search(product_name_value, product_name):
            continue
        matches.append(
            {
                "name": product_name_value,
                "price": product.get("price"),
                "unit": product.get("unit", ""),
                "in_stock": product.get("in_stock", False),
                "url": f"https://desigrocery.ie/product/{product.get('slug', '')}",
                "store": "Desi Grocery",
            }
        )

    return sorted(matches, key=lambda item: (not item["in_stock"], item["name"]))[:30]


def _strip_html(value):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def _walk_json_values(value):
    """Yield nested JSON-LD objects without assuming a retailer's layout."""
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_json_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_json_values(child)


def _decimal_price(value):
    try:
        return Decimal(str(value).replace("€", "").replace(",", "").strip())
    except (InvalidOperation, ValueError):
        return None


def _jsonld_products(page_html, retailer, query):
    """Read publicly embedded Product structured data from a search page."""
    listings = []
    seen = set()
    scripts = re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        page_html,
        re.IGNORECASE | re.DOTALL,
    )
    for script in scripts:
        try:
            data = json.loads(unescape(script).strip())
        except (ValueError, TypeError):
            continue
        for item in _walk_json_values(data):
            item_type = item.get("@type", "")
            if isinstance(item_type, list):
                item_type = " ".join(item_type)
            if "product" not in str(item_type).casefold():
                continue
            name = str(item.get("name", "")).strip()
            if not name or not _medicine_matches_search(name, query):
                continue
            offers = item.get("offers", {})
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            price = _decimal_price(offers.get("price") if isinstance(offers, dict) else None)
            product_url = item.get("url") or (offers.get("url") if isinstance(offers, dict) else "")
            if not price or not product_url:
                continue
            product_url = urljoin(retailer["search_url"], str(product_url))
            key = (name.casefold(), product_url)
            if key in seen:
                continue
            seen.add(key)
            listings.append({
                "store": retailer["name"], "name": name, "price": price,
                "url": product_url, "delivery": retailer["delivery"],
                "store_type": retailer["store_type"], "free_delivery": retailer["free_delivery"],
                "irish": retailer["irish"],
            })
    return listings


def _html_product_listings(page_html, retailer, query):
    """Fallback for retailer search pages that do not publish JSON-LD cards."""
    listings = []
    seen = set()
    links = list(re.finditer(
        r'(?P<tag><a\b[^>]*\bhref=["\'](?P<url>[^"\']+)["\'][^>]*>)(?P<name>.*?)</a>',
        page_html,
        re.IGNORECASE | re.DOTALL,
    ))
    for index, link in enumerate(links):
        name = _strip_html(link.group("name"))
        if not name:
            label_match = re.search(
                r'(?:aria-label|title)=["\'](?P<label>[^"\']+)["\']',
                link.group("tag"),
                re.IGNORECASE,
            )
            name = _strip_html(label_match.group("label")) if label_match else ""
        if not name or len(name) > 180 or not _medicine_matches_search(name, query):
            continue
        # Retailer cards often contain image, title and basket links before the
        # price. Read a small local region rather than stopping at the next
        # anchor, otherwise H&B product prices are skipped.
        end = min(len(page_html), link.end() + 3000)
        card = _strip_html(page_html[link.start():end])
        price_matches = list(re.finditer(r'(?:€|&euro;|â‚¬)\s*(\d+(?:[,.]\d{1,2})?)', card, re.IGNORECASE))
        # Retailers often show a lower unit cost first, for example
        # "€0.04 / 1 tablet", followed by the actual sale price "€3.95".
        # Skip unit-price amounts and keep the first real product price. This
        # also preserves the discounted price when an old price follows it.
        price_match = next(
            (
                match for match in price_matches
                if not re.match(r'\s*\*?\s*/\s*\d', card[match.end():])
            ),
            None,
        )
        if price_match is None:
            continue
        price = _decimal_price(price_match.group(1))
        if price is None:
            continue
        product_url = urljoin(retailer["search_url"], unescape(link.group("url")))
        if product_url.startswith("javascript:"):
            continue
        key = (name.casefold(), product_url)
        if key in seen:
            continue
        seen.add(key)
        listings.append({
            "store": retailer["name"], "name": name, "price": price,
            "url": product_url, "delivery": retailer["delivery"],
            "store_type": retailer["store_type"], "free_delivery": retailer["free_delivery"],
            "irish": True,
        })
    return listings


def _find_medicine_retailer_listings(retailer, query):
    """Fetch only a retailer's public search response and cache it briefly."""
    # Version the key so a corrected price parser never serves an earlier
    # cached unit price.
    cache_key = f"medicine-search-v5:{retailer['name']}:{query.casefold()}"
    failed_cache_key = f"medicine-search-failed-v5:{retailer['name']}:{query.casefold()}"
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    previous_failure = cache.get(failed_cache_key)
    if previous_failure:
        raise OSError(previous_failure)
    search_url = retailer["search_url"].format(query=quote_plus(query))
    try:
        page_html = _fetch_public_page(search_url)
        listings = _jsonld_products(page_html, retailer, query)
        if not listings:
            listings = _html_product_listings(page_html, retailer, query)
    except (HTTPError, URLError, TimeoutError, OSError) as error:
        # Do not hit a retailer again on every refresh after it has rate-limited
        # or blocked this exact search. The page will retry after ten minutes.
        cache.set(failed_cache_key, str(error), 600)
        raise
    cache.set(cache_key, listings, 600)
    return listings


def _parse_asian_grocery_products(page_html):
    """Extract product cards from Store.link's server-rendered category pages."""
    product_link = re.compile(r"href=[\"'](?P<url>/product/[^\"'#?]+)[\"']", re.IGNORECASE)
    found = list(product_link.finditer(page_html))
    products = []
    seen_urls = set()

    for index, match in enumerate(found):
        product_url = urljoin(ASIAN_GROCERY_STORE_URL, unescape(match.group("url")))
        if product_url in seen_urls:
            continue
        seen_urls.add(product_url)
        card_html = page_html[match.start():found[index + 1].start() if index + 1 < len(found) else len(page_html)]
        price_match = re.search(r"€\s*(\d+(?:[,.]\d{1,2})?)", _strip_html(card_html))
        if not price_match:
            continue

        # The product title is normally the text of the product link.  If a card
        # layout changes, its URL slug remains a useful readable fallback.
        link_end = re.search(r">(?P<title>.*?)</a>", page_html[match.end():], re.IGNORECASE | re.DOTALL)
        name = _strip_html(link_end.group("title")) if link_end else ""
        if not name or name.lower().startswith("image"):
            slug = unquote(match.group("url").split("/product/", 1)[1]).split("/", 1)[0]
            name = slug.replace("-", " ").title()

        products.append(
            {
                "name": name,
                "price": Decimal(price_match.group(1).replace(",", ".")),
                "unit": "",
                "in_stock": True,
                "url": product_url,
                "store": "Asian Grocery",
            }
        )
    return products


def _get_asian_grocery_catalogue():
    """Read public Store.link category pages once every ten minutes."""
    cached_products = cache.get("asian_grocery_products_v1")
    if cached_products is not None:
        return cached_products

    home_page = _fetch_public_page(ASIAN_GROCERY_STORE_URL)
    category_paths = sorted(set(re.findall(r"href=[\"'](/category/[^\"'#?]+)", home_page, re.IGNORECASE)))
    if not category_paths:
        raise ValueError("Asian Grocery did not provide any catalogue categories")

    products = []
    # Category pages are independent, so load them together rather than making
    # the search page wait for each category one by one.
    with ThreadPoolExecutor(max_workers=6) as executor:
        futures = [executor.submit(_fetch_public_page, urljoin(ASIAN_GROCERY_STORE_URL, path)) for path in category_paths]
        for future in as_completed(futures):
            try:
                products.extend(_parse_asian_grocery_products(future.result()))
            except (HTTPError, URLError, TimeoutError, OSError) as error:
                logger.warning("Asian Grocery category lookup failed: %s", error)

    unique_products = {product["url"]: product for product in products}
    catalogue = list(unique_products.values())
    cache.set("asian_grocery_products_v1", catalogue, 600)
    return catalogue


def _find_asian_grocery_prices(product_name):
    return sorted(
        (product for product in _get_asian_grocery_catalogue() if _product_matches_search(product["name"], product_name)),
        key=lambda item: item["name"],
    )[:30]


def _get_lidl_saggart_weekly_offers(force_refresh=False):
    """Read publicly embedded Lidl Ireland weekly-offer product data."""
    cache_key = "lidl-ireland-saggart-weekly-offers-v2"
    if not force_refresh:
        cached_offers = cache.get(cache_key)
        if cached_offers is not None:
            return cached_offers

    page_html = _fetch_public_page(LIDL_IRELAND_OFFERS_URL)
    offers = []
    seen_urls = set()
    payloads = (
        (page_html, "&quot;"),
        (unescape(page_html).replace(r'\"', '"'), '"'),
    )
    for payload, quote in payloads:
        product_url_pattern = re.compile(
            rf'{re.escape(quote)}canonicalUrl{re.escape(quote)}:{re.escape(quote)}(?P<url>.*?){re.escape(quote)}',
            re.IGNORECASE,
        )
        for match in product_url_pattern.finditer(payload):
            card_start = payload.rfind(
                f"{quote}variants{quote}", max(0, match.start() - 12000), match.start()
            )
            if card_start == -1:
                continue
            card = payload[card_start:match.end() + 800]
            titles = re.findall(
                rf'{re.escape(quote)}fullTitle{re.escape(quote)}:{re.escape(quote)}(.*?){re.escape(quote)}',
                card,
                re.IGNORECASE,
            )
            product_url = unescape(match.group("url")).strip()
            title = unescape(titles[-1]).strip() if titles else ""
            if not title or not product_url or product_url in seen_urls:
                continue
            prices = re.findall(
                rf'{re.escape(quote)}price{re.escape(quote)}:(\d+(?:\.\d{{1,2}})?)',
                card,
                re.IGNORECASE,
            )
            if not prices:
                continue
            product_text = unescape(card)
            discount_match = re.search(r"(?:[2-9]\d|100)\s*%\s*(?:off|discount)", product_text, re.IGNORECASE)
            brands = re.findall(
                rf'{re.escape(quote)}brand{re.escape(quote)}:\{{.*?{re.escape(quote)}name{re.escape(quote)}:{re.escape(quote)}(.*?){re.escape(quote)}',
                card, re.IGNORECASE,
            )
            packaging = re.findall(
                rf'{re.escape(quote)}packaging{re.escape(quote)}:\{{{re.escape(quote)}text{re.escape(quote)}:{re.escape(quote)}(.*?){re.escape(quote)}',
                card, re.IGNORECASE,
            )
            images = re.findall(
                rf'{re.escape(quote)}image{re.escape(quote)}:{re.escape(quote)}(.*?){re.escape(quote)}',
                card, re.IGNORECASE,
            )
            start_dates = re.findall(
                rf'{re.escape(quote)}startDate{re.escape(quote)}:{re.escape(quote)}(.*?){re.escape(quote)}',
                card, re.IGNORECASE,
            )
            end_dates = re.findall(
                rf'{re.escape(quote)}endDate{re.escape(quote)}:{re.escape(quote)}(.*?){re.escape(quote)}',
                card, re.IGNORECASE,
            )
            offers.append(
                {
                    "name": title,
                    "brand": unescape(brands[-1]) if brands else "",
                    "price": _decimal_price(prices[-1]),
                    "unit": unescape(packaging[-1]) if packaging else "",
                    "start_date": start_dates[-1] if start_dates else "",
                    "end_date": end_dates[-1] if end_dates else "",
                    "discount": discount_match.group(0).upper() if discount_match else "",
                    "image": unescape(images[-1]) if images else "",
                    "url": urljoin(LIDL_IRELAND_OFFERS_URL, product_url),
                }
            )
            seen_urls.add(product_url)

    offers.sort(key=lambda offer: (not bool(offer["discount"]), offer["name"].casefold()))
    cache.set(cache_key, offers[:100], 1800)
    return offers[:100]


def _comparison_key(match):
    """Create a stable key so equivalent retailer listings sit on one row."""
    generic_tokens = {"ata", "wheat", "flour", "chakki", "whole", "kg", "g", "gm"}
    tokens = [token for token in _search_tokens(match["name"]) if token not in generic_tokens]
    # Keep the brand and pack size, while ignoring generic terms such as Atta.
    return " ".join(tokens)


def _build_comparison_rows(matches):
    grouped = {}
    for match in matches:
        key = _comparison_key(match)
        grouped.setdefault(key, {"desi": [], "asian": []})
        source = "desi" if match["store"] == "Desi Grocery" else "asian"
        grouped[key][source].append(match)

    rows = []
    for comparison_name, listings in grouped.items():
        for source_list in listings.values():
            source_list.sort(
                key=lambda item: Decimal(str(item["price"])) if item["price"] is not None else Decimal("999999")
            )
        row_count = max(len(listings["desi"]), len(listings["asian"]))
        for index in range(row_count):
            desi = listings["desi"][index] if index < len(listings["desi"]) else None
            asian = listings["asian"][index] if index < len(listings["asian"]) else None
            prices = [item["price"] for item in (desi, asian) if item and item["price"] is not None]
            rows.append(
                {
                    "desi": desi,
                    "asian": asian,
                    "sort_name": comparison_name,
                    "sort_price": min(prices) if prices else Decimal("999999"),
                }
            )
    return sorted(rows, key=lambda row: (row["sort_name"], row["sort_price"]))


def _mask_email(email):
    """Keep enough information for diagnostics without logging full addresses."""
    local, separator, domain = email.partition("@")
    if not separator:
        return "[invalid email]"
    return f"{local[:2]}***@{domain}"


def _grocery_products_for_user(user):
    """Return starter products with the current user's customisations applied."""
    overridden_starter_ids = GroceryProduct.objects.filter(
        user=user,
        source_product__isnull=False,
    ).values("source_product_id")
    return GroceryProduct.objects.filter(
        Q(user=user) | Q(user__isnull=True)
    ).exclude(
        user__isnull=True,
        id__in=overridden_starter_ids,
    )


def _public_site_url(request):
    return settings.SITE_URL or request.build_absolute_uri("/").rstrip("/")


def public_home(request):
    site_url = _public_site_url(request)
    return render(
        request,
        "inventory/public_home.html",
        {"canonical_url": f"{site_url}/"},
    )


def robots_txt(request):
    site_url = _public_site_url(request)
    content = "\n".join(
        [
            "User-agent: *",
            "Allow: /",
            "Disallow: /dashboard/",
            "Disallow: /login/",
            "Disallow: /register/",
            "Disallow: /forgot-password/",
            "Disallow: /my-shopping-list/",
            "Disallow: /expenses/",
            "Disallow: /grocery-catalogue/",
            "Disallow: /admin/",
            f"Sitemap: {site_url}/sitemap.xml",
            "",
        ]
    )
    return HttpResponse(content, content_type="text/plain")


def sitemap_xml(request):
    site_url = _public_site_url(request)
    content = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{site_url}/</loc><changefreq>weekly</changefreq><priority>1.0</priority></url>\n"
        "</urlset>\n"
    )
    return HttpResponse(content, content_type="application/xml")


def pwa_manifest(request):
    """Browser manifest for Grocerly's installable web application."""
    manifest = {
        "id": "/",
        "name": "Grocerly",
        "short_name": "Grocerly",
        "description": "Private kitchen inventory, shopping lists and grocery expenses.",
        "start_url": reverse("dashboard"),
        "scope": "/",
        "display": "standalone",
        "background_color": "#fffaf5",
        "theme_color": "#f97316",
        "icons": [
            {
                "src": "/pwa-icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/pwa-icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            }
        ],
    }
    response = HttpResponse(json.dumps(manifest), content_type="application/manifest+json")
    response["Cache-Control"] = "no-cache"
    return response


def pwa_icon(request, size):
    """Serve PWA icons without depending on a platform static-file build step."""
    if size not in (192, 512):
        return HttpResponse(status=404)
    icon_path = settings.BASE_DIR / "inventory" / "static" / "inventory" / f"icon-{size}.png"
    response = FileResponse(icon_path.open("rb"), content_type="image/png")
    response["Cache-Control"] = "public, max-age=604800"
    return response


def inventory_static_asset(request, asset_name):
    """Small asset fallback when a deployment has not run collectstatic yet."""
    content_types = {
        "favicon.png": "image/png",
        "favicon.svg": "image/svg+xml",
        "icon-192.png": "image/png",
        "icon-512.png": "image/png",
        "pwa-register.js": "application/javascript",
    }
    content_type = content_types.get(asset_name)
    if content_type is None:
        return HttpResponse(status=404)

    asset_path = settings.BASE_DIR / "inventory" / "static" / "inventory" / asset_name
    response = FileResponse(asset_path.open("rb"), content_type=content_type)
    response["Cache-Control"] = "public, max-age=86400"
    return response


def service_worker(request):
    """Cache only public app assets; private household data always stays network-only."""
    script = '''const CACHE_NAME = "grocerly-shell-v1";
const APP_ASSETS = ["/manifest.webmanifest", "/pwa-icon-192.png", "/pwa-icon-512.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_ASSETS)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(() => new Response(
      "<!doctype html><title>Grocerly is offline</title><meta name=viewport content='width=device-width,initial-scale=1'><style>body{font-family:Arial,sans-serif;background:#fffaf5;color:#1f2937;margin:0;padding:48px 24px}main{max-width:440px;margin:auto;background:#fff;padding:28px;border-radius:12px;border-top:4px solid #f97316}h1{margin-top:0}</style><main><h1>You are offline</h1><p>Reconnect to view your private Grocerly data. Your data has not been cached on this device.</p></main>",
      {headers: {"Content-Type": "text/html; charset=utf-8"}}
    )));
    return;
  }
  if (url.origin === self.location.origin && url.pathname.startsWith("/static/")) {
    event.respondWith(caches.match(request).then((cached) => cached || fetch(request).then((response) => {
      const copy = response.clone();
      caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
      return response;
    }))));
  }
});'''
    response = HttpResponse(script, content_type="application/javascript")
    response["Cache-Control"] = "no-cache"
    response["Service-Worker-Allowed"] = "/"
    return response


@login_required
def dashboard(request, show_inventory_list=False):
    search_query = request.GET.get("search", "")
    category_id = request.GET.get("category", "")

    # Get all inventory items first
    all_items = InventoryItem.objects.filter(user=request.user).select_related("category")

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
    
    categories = Category.objects.all()
    paginator = Paginator(items, 50)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    if request.method == "POST" and "bulk_update" in request.POST:
        updated_count = 0
        invalid_count = 0
        for item in page_obj.object_list:
            form = InventoryItemForm(
                {
                    "name": request.POST.get(f"name_{item.id}", ""),
                    "category": request.POST.get(f"category_{item.id}", ""),
                    "quantity": request.POST.get(f"quantity_{item.id}", ""),
                    "unit": request.POST.get(f"unit_{item.id}", ""),
                    "minimum_quantity": request.POST.get(f"minimum_quantity_{item.id}", ""),
                    "expiry_date": request.POST.get(f"expiry_date_{item.id}", ""),
                },
                instance=item, user=request.user,
            )
            if form.is_valid():
                form.save()
                updated_count += 1
            else:
                invalid_count += 1

        if updated_count:
            messages.success(request, f"Updated {updated_count} inventory item(s).")
        if invalid_count:
            messages.error(request, f"{invalid_count} item(s) were not updated because a value was invalid.")
        return_query = request.POST.get("return_query", "")
        return redirect(f"{reverse('dashboard')}?{return_query}" if return_query else "dashboard")

    # Get shopping list items for the dashboard
    shopping_items = ShoppingListItem.objects.filter(user=request.user)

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
        "bulk_edit": request.GET.get("bulk_edit") == "1",
        "return_query": request.GET.copy().urlencode().replace("bulk_edit=1", "").strip("&"),
        "show_inventory_list": show_inventory_list,
    }

    return render(request, "inventory/dashboard.html", context)


@login_required
def inventory_list(request):
    return dashboard(request, show_inventory_list=True)


@login_required
def add_product(request):
    if request.method == "POST":
        form = InventoryItemForm(request.POST, user=request.user)

        if form.is_valid():
            inventory_item = form.save(commit=False)
            inventory_item.user = request.user
            inventory_item.save()
            messages.success(request, "Product added successfully!")
            return redirect("dashboard")
    else:
        form = InventoryItemForm(user=request.user)

    return render(request, "inventory/add_product.html", {"form": form})


@login_required
def delete_product(request, product_id):
    if request.method == "POST":
        item = get_object_or_404(InventoryItem, id=product_id, user=request.user)
        item.delete()

    return redirect("dashboard")



@login_required
def edit_product(request, product_id):
    item = get_object_or_404(InventoryItem, id=product_id, user=request.user)

    if request.method == "POST":
        form = InventoryItemForm(request.POST, instance=item, user=request.user)

        if form.is_valid():
            form.save()
            messages.success(request, "Product updated successfully!")
            return redirect("dashboard")
    else:
        form = InventoryItemForm(instance=item, user=request.user)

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

        selected_products = _grocery_products_for_user(request.user).filter(
            id__in=selected_ids,
            is_active=True,
        )

        existing_names = {
            name.lower()
            for name in ShoppingListItem.objects.filter(user=request.user).values_list(
                "name", flat=True
            )
        }

        added_count = 0

        for product in selected_products:
            if product.name.lower() not in existing_names:
                ShoppingListItem.objects.create(
                    user=request.user,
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

        return redirect("my_shopping_list")

    # Mark an item as complete or undo completion
    if request.method == "POST" and "complete_id" in request.POST:
        item = get_object_or_404(ShoppingListItem, id=request.POST.get("complete_id"), user=request.user)
        item.is_completed = not item.is_completed
        item.save()
        return redirect("shopping_list")

    # Delete an item
    if request.method == "POST" and "delete_id" in request.POST:
        item = get_object_or_404(ShoppingListItem, id=request.POST.get("delete_id"), user=request.user)
        item.delete()
        messages.success(request, "Item removed from shopping list!")
        return redirect("shopping_list")

    status_filter = request.GET.get("status", "all")
    shopping_items = ShoppingListItem.objects.filter(user=request.user)

    if status_filter == "pending":
        shopping_items = shopping_items.filter(is_completed=False)
    elif status_filter == "completed":
        shopping_items = shopping_items.filter(is_completed=True)

    # Load available grocery products
    grocery_products = _grocery_products_for_user(request.user).filter(
        is_active=True
    ).select_related("category")

    # Load categories that contain available grocery products
    grocery_categories = Category.objects.filter(
        grocery_products__in=grocery_products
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
def bulk_add_grocery_products(request, category_id):
    """Add one or more catalogue products to the category selected on screen."""
    if request.method != "POST":
        return redirect("shopping_list")

    category = get_object_or_404(Category, id=category_id)
    submitted_names = [
        name.strip()
        for name in request.POST.getlist(f"product_names_{category.id}")
        if name.strip()
    ]
    unique_names = []
    seen_names = set()
    for name in submitted_names:
        normalized_name = name.casefold()
        if normalized_name not in seen_names:
            unique_names.append(name)
            seen_names.add(normalized_name)

    existing_products = {
        product.name.casefold(): product
        for product in _grocery_products_for_user(request.user).select_related("category")
    }
    new_products = []
    conflicts = []
    for name in unique_names:
        existing_product = existing_products.get(name.casefold())
        if existing_product:
            conflicts.append(f"{name} ({existing_product.category.name})")
        else:
            new_products.append(
                GroceryProduct(user=request.user, name=name, category=category, default_unit="pcs")
            )
    GroceryProduct.objects.bulk_create(new_products)

    if new_products:
        messages.success(request, f"Added {len(new_products)} product(s) to {category.name}.")
    if conflicts:
        messages.error(
            request,
            f"Already in the catalogue: {', '.join(conflicts)}. "
            f"They were not added to {category.name}.",
        )
    if not submitted_names:
        messages.error(request, "Enter at least one product name.")
    return redirect("shopping_list")


@login_required
def add_grocery_product(request):
    if request.method == "POST":
        form = GroceryProductForm(request.POST, user=request.user)
        if form.is_valid():
            product = form.save(commit=False)
            new_category_name = form.cleaned_data["new_category_name"].strip()
            new_category_to_create = None
            if new_category_name:
                category = Category.objects.filter(name__iexact=new_category_name).first()
                if category is not None:
                    product.category = category
                else:
                    new_category_to_create = new_category_name
            existing_product = _grocery_products_for_user(request.user).filter(
                name__iexact=product.name.strip()
            ).select_related("category").first()
            if existing_product:
                form.add_error(
                    "name",
                    f"This product already exists in the {existing_product.category.name} category.",
                )
            else:
                if new_category_to_create:
                    product.category = Category.objects.create(name=new_category_to_create)
                product.user = request.user
                product.save()
                messages.success(
                    request,
                    "Grocery product added successfully!"
                )
                return redirect("shopping_list")
    else:
        form = GroceryProductForm(user=request.user)

    return render(
        request,
        "inventory/add_grocery_product.html",
        {"form": form}
    )


@login_required
def edit_grocery_product(request, product_id):
    product = get_object_or_404(
        _grocery_products_for_user(request.user), id=product_id
    )
    if product.user_id is None:
        starter_product = product
        product = GroceryProduct.objects.filter(
            user=request.user, source_product=starter_product
        ).first() or starter_product
    else:
        starter_product = product.source_product

    if request.method == "POST":
        if product.user_id is None:
            product = GroceryProduct(user=request.user, source_product=product)
        form = GroceryProductForm(request.POST, instance=product, user=request.user)

        if form.is_valid():
            form.save()
            messages.success(
                request,
                "Grocery product updated successfully!"
            )
            return redirect("shopping_list")
    else:
        form = GroceryProductForm(instance=product, user=request.user)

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
    product = get_object_or_404(
        _grocery_products_for_user(request.user), id=product_id
    )

    if request.method == "POST":
        if product.user_id is None:
            GroceryProduct.objects.update_or_create(
                user=request.user,
                source_product=product,
                defaults={
                    "name": product.name,
                    "category": product.category,
                    "default_unit": product.default_unit,
                    "is_active": False,
                },
            )
        else:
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
        item = get_object_or_404(ShoppingListItem, id=request.POST.get("complete_id"), user=request.user)
        item.is_completed = not item.is_completed
        item.save()
        return redirect("my_shopping_list")

    # Delete an item
    if request.method == "POST" and "delete_id" in request.POST:
        item = get_object_or_404(ShoppingListItem, id=request.POST.get("delete_id"), user=request.user)
        item.delete()
        messages.success(request, "Item removed from shopping list!")
        return redirect("my_shopping_list")

    if request.method == "POST" and "clear_shopping_list" in request.POST:
        deleted_count, _ = ShoppingListItem.objects.filter(user=request.user).delete()
        messages.success(request, f"Cleared {deleted_count} shopping-list item(s).")
        return redirect("my_shopping_list")

    if request.method == "POST" and "add_to_calculator" in request.POST:
        selected_ids = [item_id for item_id in request.POST.getlist("calculator_item_ids") if item_id.isdigit()]
        # Only add new selections. Existing calculator rows, including their
        # quantities and entered prices, are deliberately left untouched.
        new_calculator_item_ids = list(ShoppingListItem.objects.filter(
            user=request.user,
            id__in=selected_ids,
            in_calculator=False,
        ).values_list("id", flat=True))
        added_count = ShoppingListItem.objects.filter(
            id__in=new_calculator_item_ids,
        ).update(in_calculator=True)
        if added_count:
            # A newly added batch must not reuse an already-saved bill ID;
            # otherwise Save as bill is correctly treated as an idempotent
            # repeat and inventory processing is skipped.
            request.session.pop("shopping_bill_id", None)
            existing_new_ids = {
                int(item_id)
                for item_id in request.session.get("new_calculator_item_ids", [])
                if str(item_id).isdigit()
            }
            request.session["new_calculator_item_ids"] = list(
                existing_new_ids | set(new_calculator_item_ids)
            )
            messages.success(request, f"Added {added_count} item(s) to the calculator.")
        else:
            messages.info(request, "Select at least one shopping-list item to add to the calculator.")
        return redirect("my_shopping_list")

    if request.method == "POST" and "clear_calculator" in request.POST:
        ShoppingListItem.objects.filter(user=request.user, in_calculator=True).update(in_calculator=False)
        request.session.pop("shopping_bill_id", None)
        request.session.pop("new_calculator_item_ids", None)
        messages.success(request, "Calculator cleared. Your shopping list is unchanged.")
        return redirect("my_shopping_list")

    if request.method == "POST" and "save_as_bill" in request.POST:
        added_count = 0
        catalogue_added_count = 0
        invalid_count = 0
        valid_units = {value for value, _ in SHOPPING_UNIT_CHOICES}
        calculator_items = list(ShoppingListItem.objects.filter(user=request.user, in_calculator=True))
        selected_shop_name = request.POST.get("shop_name", "").strip()
        new_shop_name = request.POST.get("new_shop_name", "").strip()
        shop_name = new_shop_name if selected_shop_name == "__new_shop__" else selected_shop_name
        if selected_shop_name == "__new_shop__" and new_shop_name:
            existing_shop_name = Expense.objects.filter(user=request.user,
                shop_name__iexact=new_shop_name
            ).values_list("shop_name", flat=True).first()
            shop_name = existing_shop_name or new_shop_name
        expense_total = Decimal("0")
        invalid_price_count = 0

        for item in calculator_items:
            raw_price = request.POST.get(f"price_{item.id}", "").strip()
            raw_quantity = request.POST.get(f"quantity_{item.id}", "").strip()
            try:
                unit_price = Decimal(raw_price)
                quantity = Decimal(raw_quantity)
                if unit_price < 0 or quantity < 0:
                    raise InvalidOperation
                expense_total += unit_price * quantity
            except (InvalidOperation, ValueError):
                invalid_price_count += 1

        if not shop_name:
            messages.error(request, "Please enter a shop name.")
            return redirect("my_shopping_list")
        if invalid_price_count:
            messages.error(request, "Enter a valid price and quantity for every calculator item before saving the bill.")
            return redirect("my_shopping_list")

        # The active bill belongs to the server session. Do not accept the
        # hidden form value here: a page open before a fresh calculator batch
        # can otherwise submit an old bill ID and update that expense.
        posted_bill_id = request.session.get("shopping_bill_id")
        try:
            bill_id = uuid.UUID(str(posted_bill_id))
        except (TypeError, ValueError, AttributeError):
            bill_id = uuid.uuid4()
        request.session["shopping_bill_id"] = str(bill_id)

        # Claim the unique bill ID before writing anything. A second click or
        # concurrent request will therefore see the existing bill and stop.
        try:
            saved_bill, bill_claimed = SavedBill.objects.get_or_create(
                bill_id=bill_id, user=request.user,
                defaults={"amount": expense_total, "store_name": shop_name, "user": request.user},
            )
        except IntegrityError:
            saved_bill = SavedBill.objects.get(bill_id=bill_id, user=request.user)
            bill_claimed = False

        if not bill_claimed:
            if saved_bill.expense is None:
                messages.info(request, "This bill is already being saved. Please wait.")
                return redirect("my_shopping_list")
            if saved_bill.amount == expense_total:
                messages.info(request, "This bill has already been saved.")
                return redirect("my_shopping_list")
            if request.POST.get("confirm_bill_update") != "1":
                messages.warning(request, "This bill has a different total. Confirm whether you want to update the existing expense entry.")
                return redirect("my_shopping_list")

            saved_bill.expense.amount = expense_total
            saved_bill.expense.shop_name = shop_name
            saved_bill.expense.save(update_fields=["amount", "shop_name"])
            saved_bill.amount = expense_total
            saved_bill.store_name = shop_name
            saved_bill.save(update_fields=["amount", "store_name", "updated_at"])
            messages.success(request, f"Existing expense updated to €{expense_total:.2f}.")
            return redirect("my_shopping_list")

        for item in calculator_items:
            category_id = request.POST.get(f"category_{item.id}", "").strip()
            # A category is optional on the shopping list. An empty choice is
            # intentionally stored as Other instead of reusing a stale value.
            category = Category.objects.filter(id=category_id).first() if category_id else None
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

            # An older list can contain duplicate inventory rows for the same
            # product (for example, one in a real category and one in Other).
            # Consolidate them while saving the bill so there is one stock row.
            with transaction.atomic():
                matching_items = list(
                    InventoryItem.objects.select_for_update()
                    .select_related("category")
                    .filter(user=request.user, name__iexact=item.name)
                    .order_by("id")
                )
                if matching_items:
                    non_other_items = [
                        inventory_item
                        for inventory_item in matching_items
                        if inventory_item.category.name.casefold() != "other"
                    ]
                    matching_category_items = [
                        inventory_item
                        for inventory_item in matching_items
                        if inventory_item.category_id == category.id
                    ]
                    # Prefer an explicitly selected real category when it
                    # already exists. For an Other selection, preserve any
                    # established category instead.
                    if category.name.casefold() != "other" and matching_category_items:
                        inventory_item = matching_category_items[0]
                    elif non_other_items:
                        inventory_item = non_other_items[0]
                    else:
                        inventory_item = matching_items[0]
                    merged_quantity = quantity + sum(
                        (
                            existing_item.quantity
                            for existing_item in matching_items
                        ),
                        Decimal("0"),
                    )
                    if inventory_item.category.name.casefold() == "other" and category.name.casefold() != "other":
                        inventory_item.category = category
                    inventory_item.quantity = merged_quantity
                    inventory_item.unit = unit
                    if expiry_date:
                        inventory_item.expiry_date = expiry_date
                    inventory_item.save(
                        update_fields=["quantity", "unit", "category", "expiry_date"]
                    )
                    InventoryItem.objects.filter(
                        user=request.user,
                        id__in=[
                            existing_item.id
                            for existing_item in matching_items
                            if existing_item.id != inventory_item.id
                        ]
                    ).delete()
                else:
                    inventory_item = InventoryItem.objects.create(
                        user=request.user,
                        name=item.name,
                        category=category,
                        quantity=quantity,
                        unit=unit,
                        expiry_date=expiry_date,
                    )

            if not GroceryProduct.objects.filter(
                Q(user=request.user) | Q(user__isnull=True),
                name__iexact=item.name,
            ).exists():
                GroceryProduct.objects.create(
                    user=request.user,
                    name=item.name,
                    category=inventory_item.category,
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
        if added_count and not invalid_count:
            expense = Expense.objects.create(
                user=request.user,
                date=timezone.localdate(),
                shop_name=shop_name,
                amount=expense_total,
            )
            saved_bill.expense = expense
            saved_bill.amount = expense_total
            saved_bill.store_name = shop_name
            saved_bill.save(
                update_fields=["expense", "amount", "store_name", "updated_at"]
            )
            # A saved bill is complete. Release its shopping-list rows so the
            # same product can be selected again for a later purchase without
            # changing this bill or its recorded prices.
            ShoppingListItem.objects.filter(user=request.user, in_calculator=True).update(in_calculator=False)
            request.session.pop("shopping_bill_id", None)
            request.session.pop("new_calculator_item_ids", None)
            messages.success(
                request,
                f"Expense of €{expense_total:.2f} saved for {shop_name}."
            )
        if invalid_count:
            if saved_bill.expense is None:
                saved_bill.delete()
            messages.error(request, "Some items were skipped because their quantity, unit, or expiry date was invalid.")
        elif not added_count and saved_bill.expense is None:
            saved_bill.delete()
        return redirect("my_shopping_list")

    if request.method == "POST" and "delete_calculator_id" in request.POST:
        item = get_object_or_404(
            ShoppingListItem, id=request.POST.get("delete_calculator_id"), user=request.user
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
        for item in ShoppingListItem.objects.filter(user=request.user, in_calculator=True):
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
                user=request.user,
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
        request.session.pop("new_calculator_item_ids", None)
        return redirect("my_shopping_list")

    # Add an item directly from My Shopping List.
    if request.method == "POST":
        form = ShoppingListItemForm(request.POST)

        if form.is_valid():
            shopping_item = form.save(commit=False)
            shopping_item.user = request.user
            shopping_item.save()
            messages.success(request, "Item added to shopping list!")
            return redirect("my_shopping_list")
    else:
        form = ShoppingListItemForm()

    # A calculator tied to a completed bill is no longer active. This also
    # releases rows left selected by bills saved before the post-save cleanup
    # was introduced.
    current_bill_id = request.session.get("shopping_bill_id")
    if current_bill_id and SavedBill.objects.filter(user=request.user,
        bill_id=current_bill_id,
        expense__isnull=False,
    ).exists():
        ShoppingListItem.objects.filter(user=request.user, in_calculator=True).update(in_calculator=False)
        request.session.pop("shopping_bill_id", None)
        current_bill_id = None

    # Filter only the visible shopping list. Calculator rows retain all items,
    # so searching never removes entered calculator prices.
    search_query = request.GET.get("search", "").strip()
    all_shopping_items = ShoppingListItem.objects.filter(user=request.user)
    shopping_items = all_shopping_items
    if search_query:
        shopping_items = shopping_items.filter(name__icontains=search_query)

    saved_prices = {
        price.normalized_name: price.unit_price
        for price in ItemPrice.objects.filter(user=request.user)
    }
    for item in all_shopping_items:
        item.saved_unit_price = saved_prices.get(item.name.strip().casefold())
    calculator_items = [item for item in all_shopping_items if item.in_calculator]
    newly_added_calculator_ids = {
        int(item_id)
        for item_id in request.session.get("new_calculator_item_ids", [])
        if str(item_id).isdigit()
    }
    if calculator_items and not current_bill_id:
        current_bill_id = str(uuid.uuid4())
        request.session["shopping_bill_id"] = current_bill_id

    saved_bill_amount = None
    if current_bill_id:
        saved_bill_amount = SavedBill.objects.filter(user=request.user, bill_id=current_bill_id).values_list("amount", flat=True).first()

    shop_names = []
    seen_shop_names = set()
    for saved_shop_name in Expense.objects.filter(user=request.user).order_by("shop_name").values_list("shop_name", flat=True):
        cleaned_shop_name = saved_shop_name.strip()
        if cleaned_shop_name and cleaned_shop_name.casefold() not in seen_shop_names:
            shop_names.append(cleaned_shop_name)
            seen_shop_names.add(cleaned_shop_name.casefold())

    return render(
        request,
        "inventory/my_shopping_list.html",
        {
            "form": form,
            "shopping_items": shopping_items,
            "calculator_items": calculator_items,
            "unit_choices": SHOPPING_UNIT_CHOICES,
            "categories": Category.objects.all(),
            "search_query": search_query,
            "saved_bill_amount": saved_bill_amount,
            "current_bill_id": current_bill_id,
            "shop_names": shop_names,
            "newly_added_calculator_ids": newly_added_calculator_ids,
        }
    )


@login_required
def expense_calculator(request):
    if request.method == "POST" and "delete_selected" in request.POST:
        expense_ids = [value for value in request.POST.getlist("expense_ids") if value.isdigit()]
        if expense_ids:
            deleted_count, _ = Expense.objects.filter(user=request.user, id__in=expense_ids).delete()
            messages.success(request, f"Deleted {deleted_count} expense(s).")
        else:
            messages.error(request, "Select at least one expense to delete.")

        selected_month = request.POST.get("selected_month", "")
        redirect_url = reverse("expense_calculator") + "?show=1"
        if selected_month:
            redirect_url += f"&month={selected_month}"
        return redirect(redirect_url)

    if request.method == "POST":
        form = ExpenseForm(request.POST, user=request.user)
        if form.is_valid():
            expense = form.save(commit=False)
            expense.user = request.user
            expense.save()
            messages.success(request, "Expense saved successfully!")
            return redirect("expense_calculator")
    else:
        form = ExpenseForm(user=request.user)

    selected_month = request.GET.get("month", "")
    show_expenses = request.GET.get("show") == "1" or bool(selected_month)
    expenses = Expense.objects.none()

    if show_expenses:
        expenses = Expense.objects.filter(user=request.user)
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
def export_expenses_excel(request):
    selected_month = request.GET.get("month", "")
    expenses = Expense.objects.filter(user=request.user)
    filename_suffix = "all"

    if selected_month:
        try:
            year, month = (int(part) for part in selected_month.split("-"))
            expenses = expenses.filter(date__year=year, date__month=month)
            filename_suffix = selected_month
        except (TypeError, ValueError):
            selected_month = ""

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Expenses"
    worksheet.append(["Date", "Store name", "Amount (€)"])

    header_fill = PatternFill("solid", fgColor="F97316")
    for cell in worksheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    for expense in expenses:
        worksheet.append([expense.date, expense.shop_name, float(expense.amount)])

    total_row = worksheet.max_row + 2
    worksheet.cell(total_row, 2, "Total")
    worksheet.cell(total_row, 3, f"=SUM(C2:C{total_row - 2})")
    worksheet.cell(total_row, 2).font = Font(bold=True)
    worksheet.cell(total_row, 3).font = Font(bold=True)

    worksheet.freeze_panes = "A2"
    worksheet.column_dimensions["A"].width = 14
    worksheet.column_dimensions["B"].width = 32
    worksheet.column_dimensions["C"].width = 16
    for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row, min_col=1, max_col=3):
        row[0].number_format = "DD MMM YYYY"
        row[2].number_format = '€#,##0.00'

    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    response = HttpResponse(
        output.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    export_date = timezone.localdate().strftime("%Y-%m-%d")
    response["Content-Disposition"] = (
        f'attachment; filename="grocerly-expenses-{filename_suffix}-{export_date}.xlsx"'
    )
    return response


@login_required
def medicine_finder(request):
    product_name = request.GET.get("product", "").strip()
    listings = []
    unavailable_retailers = []
    online_retailers = [retailer for retailer in MEDICINE_RETAILERS if retailer.get("searchable", True)]
    store_names = [
        "HP Nutrition",
        "Discount Supplements Ireland",
        "McCauley Pharmacy",
    ]
    comparison_rows = []
    retailer_sections = []

    if product_name:
        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = {
                executor.submit(_find_medicine_retailer_listings, retailer, product_name): retailer
                for retailer in online_retailers
            }
            for future in as_completed(futures):
                retailer = futures[future]
                try:
                    listings.extend(future.result())
                except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
                    logger.warning("Medicine Finder lookup failed for %s: %s", retailer["name"], error)
                    unavailable_retailers.append(retailer["name"])
                except Exception:
                    logger.exception("Unexpected Medicine Finder lookup failure for %s", retailer["name"])
                    unavailable_retailers.append(retailer["name"])

        listings.sort(key=lambda item: (not item["irish"], item["price"], item["store"], item["name"]))
        if listings:
            lowest_price = listings[0]
            lowest_price["is_lowest"] = True
            comparison_rows = _build_medicine_comparison_rows(listings, store_names)
            retailer_sections = [
                {
                    "name": store_name,
                    "listings": sorted(
                        (item for item in listings if item["store"] == store_name),
                        key=lambda item: (item["name"].casefold(), item["price"]),
                    ),
                }
                for store_name in store_names
            ]
        else:
            lowest_price = None
            logger.info("Medicine Finder returned no Irish listings for search=%r", product_name)
    else:
        lowest_price = None

    return render(
        request,
        "inventory/medicine_finder.html",
        {
            "product_name": product_name,
            "listings": listings,
            "comparison_rows": comparison_rows,
            "retailer_sections": retailer_sections,
            "store_names": store_names,
            "lowest_price": lowest_price,
            "unavailable_retailers": unavailable_retailers,
            "offline_retailers": [retailer for retailer in MEDICINE_RETAILERS if not retailer.get("searchable", True)],
            "retailer_count": len(MEDICINE_RETAILERS),
        },
    )


@login_required
def compare_prices(request):
    product_name = request.GET.get("product", "").strip()
    matches = []
    comparison_rows = []
    lookup_error = ""
    lowest_price = None

    if product_name:
        try:
            matches.extend(_find_desi_grocery_prices(product_name))
        except (HTTPError, URLError, TimeoutError, OSError) as error:
            logger.warning("Desi Grocery price lookup failed: %s", error)
            lookup_error = "Desi Grocery is unavailable right now."
        except Exception:
            logger.exception("Unexpected Desi Grocery price lookup failure")
            lookup_error = "Desi Grocery could not be searched."

        try:
            matches.extend(_find_asian_grocery_prices(product_name))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
            logger.warning("Asian Grocery price lookup failed: %s", error)
            lookup_error = f"{lookup_error} Asian Grocery is unavailable right now.".strip()
        except Exception:
            logger.exception("Unexpected Asian Grocery price lookup failure")
            lookup_error = f"{lookup_error} Asian Grocery could not be searched.".strip()

        priced_matches = [match for match in matches if match["in_stock"] and match["price"] is not None]
        if priced_matches:
            lowest_price = min(priced_matches, key=lambda item: Decimal(str(item["price"])))
            for match in matches:
                match["is_lowest"] = match is lowest_price
        elif not matches:
            # This gives us a simple, privacy-safe list of terms that need a
            # new synonym or category label later.
            logger.info("Price comparison returned no results for search=%r", product_name)
        matches.sort(
            key=lambda item: (
                not item["in_stock"],
                Decimal(str(item["price"])) if item["price"] is not None else Decimal("999999"),
                item["name"],
            )
        )
        comparison_rows = _build_comparison_rows(matches)

    return render(
        request,
        "inventory/compare_prices.html",
        {
            "product_name": product_name,
            "matches": matches,
            "comparison_rows": comparison_rows,
            "lowest_price": lowest_price,
            "lookup_error": lookup_error,
            "source_url": DESI_GROCERY_CATALOGUE_URL,
            "asian_grocery_url": ASIAN_GROCERY_STORE_URL,
        },
    )


@login_required
def lidl_offers(request):
    offers = None
    lookup_error = ""
    if request.method == "POST" and "fetch_offers" in request.POST:
        try:
            offers = _get_lidl_saggart_weekly_offers(force_refresh=True)
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as error:
            logger.warning("Lidl Ireland offers lookup failed: %s", error)
            lookup_error = "Lidl Ireland offers are unavailable right now. Please try again shortly."
        except Exception:
            logger.exception("Unexpected Lidl Ireland offers lookup failure")
            lookup_error = "Lidl Ireland offers could not be loaded right now."

    return render(
        request,
        "inventory/lidl_offers.html",
        {
            "offers": offers,
            "lookup_error": lookup_error,
            "store_name": "Lidl Dublin Saggart",
            "source_url": LIDL_IRELAND_OFFERS_URL,
            "offers_fetched": offers is not None,
        },
    )


@login_required
def edit_expense(request, expense_id):
    expense = get_object_or_404(Expense, id=expense_id, user=request.user)

    if request.method == "POST":
        form = ExpenseForm(request.POST, instance=expense, user=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Expense updated successfully!")
            return redirect("expense_calculator")
    else:
        form = ExpenseForm(instance=expense, user=request.user)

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


def _send_password_reset_email(reset_code):
    recipient = reset_code.user.email
    logger.info("Sending password reset code recipient=%s", _mask_email(recipient))
    try:
        send_mail(
            "Reset your Grocerly password",
            (
                f"Your password reset code is: {reset_code.code}\n\n"
                "Enter this code on the Grocerly password reset page.\n\n"
                "This code expires in 15 minutes."
            ),
            settings.DEFAULT_FROM_EMAIL,
            [recipient],
            fail_silently=False,
        )
    except Exception:
        logger.exception("Password reset email failed recipient=%s", _mask_email(recipient))
        raise
    logger.info("Password reset email accepted by backend recipient=%s", _mask_email(recipient))


def forgot_password(request):
    if request.user.is_authenticated:
        return redirect("dashboard")

    if request.method == "POST":
        form = PasswordResetRequestForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data["email"].lower()
            User = get_user_model()
            user = User.objects.filter(email__iexact=email, is_active=True).first()
            if user:
                reset_code, _ = PasswordResetCode.objects.update_or_create(
                    user=user,
                    defaults={
                        "code": f"{secrets.randbelow(1_000_000):06d}",
                        "expires_at": timezone.now() + timedelta(minutes=15),
                    },
                )
                _send_password_reset_email(reset_code)
                request.session["password_reset_email"] = user.email
                logger.info("Password reset code generated email=%s", _mask_email(email))
            else:
                logger.info("Password reset requested for unknown email=%s", _mask_email(email))

            # Do not reveal whether an email address has an account.
            messages.success(request, "If an account exists for this email, a reset code has been sent.")
            return redirect("verify_password_reset_code")
    else:
        form = PasswordResetRequestForm()
    return render(request, "inventory/forgot_password.html", {"form": form})


def verify_password_reset_code(request):
    email = request.session.get("password_reset_email")
    if not email:
        messages.error(request, "Start the password reset process again.")
        return redirect("forgot_password")

    if request.method == "POST":
        form = PasswordResetCodeForm(request.POST)
        if form.is_valid():
            reset_code = PasswordResetCode.objects.filter(
                user__email__iexact=email,
                code=form.cleaned_data["code"],
                expires_at__gte=timezone.now(),
            ).select_related("user").first()
            if reset_code:
                request.session["password_reset_user_id"] = reset_code.user_id
                messages.success(request, "Code verified. Choose a new password.")
                return redirect("reset_password")
            form.add_error("code", "This code is invalid or has expired.")
            logger.warning("Password reset code rejected email=%s", _mask_email(email))
    else:
        form = PasswordResetCodeForm()
    return render(request, "inventory/verify_password_reset.html", {"form": form})


def reset_password(request):
    user_id = request.session.get("password_reset_user_id")
    User = get_user_model()
    user = User.objects.filter(id=user_id, is_active=True).first()
    if user is None or not PasswordResetCode.objects.filter(
        user=user, expires_at__gte=timezone.now()
    ).exists():
        messages.error(request, "Verify your reset code before choosing a new password.")
        return redirect("forgot_password")

    if request.method == "POST":
        form = SetPasswordForm(request.POST)
        if form.is_valid():
            user.set_password(form.cleaned_data["password"])
            user.save(update_fields=["password"])
            PasswordResetCode.objects.filter(user=user).delete()
            request.session.pop("password_reset_user_id", None)
            request.session.pop("password_reset_email", None)
            messages.success(request, "Password updated. You can now log in.")
            logger.info("Password reset completed user_id=%s", user.id)
            return redirect("login")
    else:
        form = SetPasswordForm()
    return render(request, "inventory/reset_password.html", {"form": form})


def logout_view(request):
    logout(request)
    return redirect("login")

