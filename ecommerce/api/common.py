# Copyright (c) 2024, Zain-ul-Abdin and contributors
# For license information, please see license.txt

"""Shared helpers for the Ecommerce API layer: pricing, stock, money formatting."""

import frappe
from frappe.utils import flt, fmt_money

# Selling price list used for storefront prices. Falls back to the first enabled
# selling price list if this one does not exist on the site.
DEFAULT_PRICE_LIST = "Retail"


def price_list():
	if frappe.db.exists("Price List", DEFAULT_PRICE_LIST):
		return DEFAULT_PRICE_LIST
	return frappe.db.get_value("Price List", {"selling": 1, "enabled": 1}, "name") or DEFAULT_PRICE_LIST


def currency():
	return frappe.db.get_value("Price List", price_list(), "currency") or "PKR"


def money(value):
	"""Format a number as the storefront currency string, e.g. ``Rs 1,249.00``."""
	return fmt_money(flt(value), currency=currency())


def can_see_prices():
	"""Prices are for logged-in customers only. Checked once per request."""
	if "ecommerce_can_see_prices" not in frappe.local.flags:
		from ecommerce.api.auth import get_current_customer_session

		frappe.local.flags.ecommerce_can_see_prices = bool(get_current_customer_session())
	return frappe.local.flags.ecommerce_can_see_prices


def price_fields(rate):
	"""Price values for a product payload. A guest gets no price, only whether it can be ordered."""
	can_order = flt(rate) > 0
	if can_see_prices():
		return {"price": money(rate), "price_value": rate, "price_hidden": False, "can_order": can_order}
	return {"price": None, "price_value": None, "price_hidden": True, "can_order": can_order}


def get_price(item_code):
	rate = frappe.db.get_value(
		"Item Price",
		{"item_code": item_code, "price_list": price_list(), "selling": 1},
		"price_list_rate",
	)
	return flt(rate)


def get_stock(item_code):
	"""Sellable qty from the Item's own stock fields (not ERPNext Bin).

	Matches the mobile API: Threshold Stock when "Set Threshold" is on,
	otherwise Available Stock. Total Stock is the gross figure and is not
	used for availability, since Available Stock already nets out orders.
	"""
	row = frappe.db.get_value(
		"Item", item_code, ["available_stock", "threshold_stock", "set_threshold"], as_dict=True
	)
	if not row:
		return 0.0
	return flt(row.threshold_stock if row.set_threshold else row.available_stock)
