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


def case_pack_qty(value):
	"""Pieces per case from Item.custom_case_pack (a Data field), or 0 when unset or not a number."""
	return flt(str(value or "").strip())


def get_case_pack(item_code):
	return case_pack_qty(frappe.db.get_value("Item", item_code, "custom_case_pack"))


def price_fields(rate, case_pack=None):
	"""Price values for a product payload. A guest gets no price, only whether it can be ordered.

	The Item Price is the case price. As in Cotton Valley's catalogs, the piece
	price is the case price divided by the case pack, shown when the pack is 1 or more.
	"""
	can_order = flt(rate) > 0
	pack = case_pack_qty(case_pack)
	pack_label = f"{pack:g}" if pack >= 1 else None
	if can_see_prices():
		piece = flt(rate) / pack if pack >= 1 and flt(rate) > 0 else None
		return {
			"price": money(rate),
			"price_value": rate,
			"piece_price": money(piece) if piece is not None else None,
			"piece_price_value": piece,
			"case_pack": pack_label,
			"price_hidden": False,
			"can_order": can_order,
		}
	return {
		"price": None,
		"price_value": None,
		"piece_price": None,
		"piece_price_value": None,
		"case_pack": pack_label,
		"price_hidden": True,
		"can_order": can_order,
	}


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
