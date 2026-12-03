"""Shared helpers for the sales app API."""

import functools
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint, flt, get_url, getdate, nowdate, strip_html

# The company name the app uses. The app never needs the site's real Company
# name: every reply uses this one, and every order uses get_company().
APP_COMPANY = "DollarBasket"
DEFAULT_PRICE_LIST = "Retail"


# --- who is calling ---------------------------------------------------------

def find_sales_person(user=None):
	"""Return (employee, sales_person) for the user. Either can be None."""
	user = user or frappe.session.user
	if not user or user == "Guest":
		return None, None
	employee = frappe.db.get_value(
		"Employee",
		{"user_id": user, "status": "Active"},
		["name", "employee_name", "cell_number"],
		as_dict=True,
	)
	if not employee:
		return None, None
	sales_person = frappe.db.get_value(
		"Sales Person",
		{"employee": employee.name, "enabled": 1, "is_group": 0},
		["name", "sales_person_name", "parent_sales_person", "employee"],
		as_dict=True,
	)
	return employee, sales_person


def require_sales_person():
	"""Return the caller's Sales Person name, or refuse the request."""
	sales_person = find_sales_person()[1]
	if not sales_person:
		frappe.throw(_("Only sales staff can use the app."), frappe.PermissionError)
	return sales_person.name


def customers_of(sales_person):
	return set(
		frappe.get_all(
			"Sales Team",
			filters={"parenttype": "Customer", "sales_person": sales_person},
			pluck="parent",
			limit_page_length=0,
		)
	)


def require_customer(customer, sales_person):
	"""Refuse a customer that is unknown, disabled or belongs to another sales person."""
	if not customer:
		frappe.throw(_("Customer is required."))
	row = frappe.db.get_value("Customer", customer, ["name", "disabled"], as_dict=True)
	if not row:
		frappe.throw(_("Customer {0} was not found.").format(customer))
	if row.disabled:
		frappe.throw(_("This customer is disabled."))
	if row.name not in customers_of(sales_person):
		frappe.throw(_("This customer is not assigned to you."))
	return row.name


# --- site settings ----------------------------------------------------------

def get_company():
	company = frappe.db.get_single_value("Global Defaults", "default_company")
	if not company:
		frappe.throw(_("Default company is not configured."))
	return company


def get_warehouse(company):
	return frappe.db.get_value("Warehouse", {"company": company, "is_group": 0, "disabled": 0}, "name")


def price_lists():
	"""Selling price lists a sales person can quote: enabled, and with prices in them."""
	enabled = frappe.get_all("Price List", filters={"selling": 1, "enabled": 1}, pluck="name", order_by="name")
	used = set(
		frappe.get_all("Item Price", filters={"selling": 1}, pluck="price_list", distinct=True, limit_page_length=0)
	)
	return [name for name in enabled if name in used] or enabled


# --- small converters -------------------------------------------------------

def text(value):
	return str(value).strip() if value is not None else ""


def or_none(value):
	"""Blank and zero values become null, so the app shows nothing instead of 0."""
	return value if value not in ("", 0, 0.0) else None


def file_url(path):
	"""Full address of a public picture. Private files need a login, so they are left out."""
	path = text(path)
	if not path:
		return None
	if path.startswith(("http://", "https://")):
		return path
	if path.startswith("/private/"):
		return None
	return get_url(quote("/" + path.lstrip("/"), safe="/%:"))


def as_dict(value):
	value = frappe.parse_json(value) if isinstance(value, str) and value.strip() else value
	return frappe._dict(value) if isinstance(value, dict) else frappe._dict()


def as_list(value):
	value = frappe.parse_json(value) if isinstance(value, str) and value.strip() else value
	return value if isinstance(value, list) else []


# --- errors -----------------------------------------------------------------

def report_errors(fn):
	"""Turn a refused save into ``{"status": "error", "message": ...}``.

	Anything else (no permission, database trouble, a bug) stays an HTTP error.
	"""

	@functools.wraps(fn)
	def wrapper(**kwargs):
		kwargs.pop("cmd", None)
		try:
			return fn(**kwargs)
		except frappe.TimestampMismatchError:
			raise
		except (frappe.ValidationError, frappe.DuplicateEntryError) as e:
			frappe.db.rollback()
			frappe.clear_messages()
			return {"status": "error", "message": strip_html(str(e)) or _("Please check the details and try again.")}

	return wrapper


# --- prices -----------------------------------------------------------------

def price_map(item_codes=None):
	"""``({item_code: {price_list: rate}}, {item_code: unit})`` for general valid prices.

	Like the website, the price is used as it is whatever its unit (prices are
	per case while most items are kept in "Nos"), and the newest one wins.
	"""
	filters = {"selling": 1, "price_list": ["in", price_lists() or [""]]}
	if item_codes is not None:
		filters["item_code"] = ["in", list(item_codes) or [""]]
	rows = frappe.get_all(
		"Item Price",
		filters=filters,
		fields=["item_code", "price_list", "price_list_rate", "uom", "customer", "valid_from", "valid_upto"],
		order_by="modified asc",
		limit_page_length=0,
	)
	today = getdate(nowdate())
	prices, units = {}, {}
	for row in rows:
		if row.customer or flt(row.price_list_rate) <= 0:
			continue
		if (row.valid_from and row.valid_from > today) or (row.valid_upto and row.valid_upto < today):
			continue
		# Rounded the way a saved order is, so the app's total matches the order.
		prices.setdefault(row.item_code, {})[row.price_list] = flt(row.price_list_rate, 2)
		units[row.item_code] = row.uom
	return prices, units


def sellable_stock(row):
	return cint(row.threshold_stock if row.set_threshold else row.available_stock)
