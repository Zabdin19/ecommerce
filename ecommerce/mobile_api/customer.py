import frappe
from frappe import _
from frappe.utils import cint, flt, validate_email_address

from ecommerce.mobile_api.utils import (
	APP_COMPANY,
	DEFAULT_PRICE_LIST,
	as_dict,
	customers_of,
	price_lists,
	report_errors,
	require_customer,
	require_sales_person,
	text,
)

# Offered when the site has no Payment Terms Templates, because the app's form
# needs a choice. It is saved as "no payment terms".
NO_PAYMENT_TERMS = "To be confirmed"


# --- reading ----------------------------------------------------------------

@frappe.whitelist()
def get_all_customers():
	"""The customers assigned to the signed-in sales person."""
	sales_person = require_sales_person()
	return {"status": "success", "data": customer_rows(customers_of(sales_person))}


def customer_rows(names):
	names = list(names)
	if not names:
		return []
	customers = frappe.get_all(
		"Customer",
		filters={"name": ["in", names]},
		fields=[
			"name", "customer_name", "custom_email_address", "email_id", "custom_phone_number", "mobile_no",
			"custom_company_name", "default_price_list", "disabled", "creation", "modified",
		],
		order_by="customer_name asc",
		limit_page_length=0,
	)
	addresses = _addresses(names)
	team = {}
	for row in frappe.get_all(
		"Sales Team",
		filters={"parenttype": "Customer", "parent": ["in", names]},
		fields=["parent", "sales_person"],
		order_by="idx asc",
		limit_page_length=0,
	):
		team.setdefault(row.parent, []).append(row.sales_person)
	orders = {
		row[0]: row[1:]
		for row in frappe.db.sql(
			"""select customer, count(*), sum(base_grand_total), max(transaction_date)
			from `tabSales Order` where docstatus = 1 and customer in %s group by customer""",
			(names,),
		)
	}
	return [_customer(c, addresses.get(c.name, []), team.get(c.name, []), orders.get(c.name)) for c in customers]


def _customer(c, addresses, team, orders):
	count, amount, last = orders or (0, 0, None)
	return {
		"id": c.name,
		"name": c.customer_name,
		"email": c.custom_email_address or c.email_id,
		"phone": c.custom_phone_number or c.mobile_no,
		"company": c.custom_company_name or c.customer_name,
		"account_number": c.name,
		"price_list_for_cv": c.default_price_list or DEFAULT_PRICE_LIST,
		"sales_person": team[0] if team else None,
		"sales_team": team,
		"additional_sales_persons": [{"id": t, "company": APP_COMPANY} for t in team[1:]],
		"disabled": cint(c.disabled),
		"active_customer": cint(c.disabled),  # in the app, 1 means disabled
		"no_of_orders": cint(count),
		"orders_amount": flt(amount),
		"last_order_date": str(last) if last else None,
		"created_at": str(c.creation),
		"updated_at": str(c.modified),
		"address": addresses,
	}


def _addresses(customers):
	links = frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Address", "link_doctype": "Customer", "link_name": ["in", list(customers)]},
		fields=["parent", "link_name"],
		limit_page_length=0,
	)
	rows = {
		a.name: a
		for a in frappe.get_all(
			"Address",
			filters={"name": ["in", [link.parent for link in links] or [""]], "disabled": 0},
			fields=[
				"name", "address_title", "address_type", "address_line1", "city", "state", "pincode", "country",
				"phone", "is_primary_address", "is_shipping_address",
			],
			limit_page_length=0,
		)
	}
	out = {}
	for link in links:
		if link.parent in rows:
			out.setdefault(link.link_name, []).append(address_row(rows[link.parent]))
	return out


def address_row(a):
	billing = a.address_type == "Billing"
	return {
		"id": a.name,
		"title": a.address_title,
		"street": a.address_line1,
		"address_type": a.address_type,
		"city": a.city,
		"state": a.state,
		"pincode": a.pincode,
		"country": a.country,
		"phone": a.phone,
		"is_default": cint(a.is_primary_address if billing else a.is_shipping_address),
	}


@frappe.whitelist()
def get_customer_form_options():
	require_sales_person()
	terms = frappe.get_all("Payment Terms Template", pluck="name", order_by="name", limit_page_length=0)
	return {
		"status": "success",
		"data": {"price_levels": price_lists(), "payment_terms": terms or [NO_PAYMENT_TERMS]},
	}


# --- addresses --------------------------------------------------------------

def _set_address(doc, data, address_type, is_default):
	values = {
		"address_title": text(data.get("address_title") or data.get("title")) or doc.address_title,
		"address_line1": text(data.get("address_line1") or data.get("street")),
		"city": text(data.get("city")),
		"state": text(data.get("state")),
		"pincode": text(data.get("pincode")),
		"country": text(data.get("country")),
		"phone": text(data.get("phone")),
	}
	for field, label in (("address_line1", _("street address")), ("city", _("city")), ("country", _("country"))):
		if not values[field]:
			frappe.throw(_("Please enter the {0}.").format(label))
	country = frappe.db.get_value("Country", values["country"], "name")
	if not country:
		frappe.throw(_("{0} is not a known country.").format(values["country"]))
	doc.update({**values, "country": country, "address_type": address_type})
	doc.set("is_primary_address" if address_type == "Billing" else "is_shipping_address", cint(is_default))


def _type(value):
	return "Billing" if text(value).lower() == "billing" else "Shipping"


def make_address(customer, data, address_type, is_default=0):
	doc = frappe.new_doc("Address")
	doc.address_title = frappe.db.get_value("Customer", customer, "customer_name")
	_set_address(doc, as_dict(data), _type(address_type), is_default)
	doc.append("links", {"link_doctype": "Customer", "link_name": customer})
	return doc.insert()


@frappe.whitelist(methods=["POST"])
@report_errors
def create_customer_address(**kwargs):
	sales_person = require_sales_person()
	customer = require_customer(text(kwargs.get("customer_id")), sales_person)
	data = as_dict(kwargs.get("address"))
	doc = make_address(
		customer, data, kwargs.get("address_type") or data.get("address_type"), kwargs.get("is_default")
	)
	return {"status": "success", "data": address_row(doc)}


@frappe.whitelist(methods=["POST"])
@report_errors
def edit_customer_address(**kwargs):
	sales_person = require_sales_person()
	customer = require_customer(text(kwargs.get("customer_id")), sales_person)
	name = text(kwargs.get("address_id"))
	require_customer_address(customer, name)
	doc = frappe.get_doc("Address", name)
	data = as_dict(kwargs.get("address"))
	_set_address(
		doc,
		data,
		_type(kwargs.get("address_type") or data.get("address_type") or doc.address_type),
		kwargs.get("is_default"),
	)
	doc.save()
	return {"status": "success", "data": address_row(doc)}


def require_customer_address(customer, address):
	if not frappe.db.exists(
		"Dynamic Link",
		{"parenttype": "Address", "parent": address, "link_doctype": "Customer", "link_name": customer},
	):
		frappe.throw(_("Address {0} was not found for this customer.").format(address))


# --- new customer -----------------------------------------------------------

@frappe.whitelist(methods=["POST"])
@report_errors
def create_customer(**kwargs):
	name = make_customer(frappe._dict(kwargs), require_sales_person())[0]
	return {"status": "success", "data": customer_rows([name])[0]}


def make_customer(data, sales_person):
	"""Create the customer and its addresses. Returns ``(name, created)``."""
	email = text(data.get("email")).lower()
	full_name = text(data.get("customer_name")) or " ".join(
		p for p in (text(data.get("first_name")), text(data.get("last_name"))) if p
	)
	company_name = text(data.get("company_name"))
	phone = text(data.get("phone"))
	if not full_name:
		frappe.throw(_("Please enter the customer's name."))
	if not email or not validate_email_address(email):
		frappe.throw(_("Please enter a valid email address."))
	if not company_name:
		frappe.throw(_("Please enter the company name."))

	existing = frappe.db.get_value("Customer", {"custom_email_address": email}, "name") or frappe.db.get_value(
		"Customer", {"email_id": email}, "name"
	)
	if existing:
		# The app sends a customer again when the first reply got lost.
		same_name = frappe.db.get_value("Customer", existing, "customer_name") == full_name
		if same_name and existing in customers_of(sales_person):
			return existing, False
		frappe.throw(_("A customer with this email already exists."))

	from ecommerce.api.account import default_customer_group, default_territory

	price_list = text(data.get("price_list_for_cv"))
	terms = text(data.get("payment_terms_for_cv"))
	doc = frappe.get_doc({
		"doctype": "Customer",
		"customer_name": full_name,
		"customer_type": "Company",
		"customer_group": default_customer_group(),
		"territory": default_territory(),
		"custom_company_name": company_name,
		"custom_email_address": email,
		"custom_last_name": text(data.get("last_name")) or None,
		"custom_phone_number": phone or None,
		"default_price_list": price_list if price_list in price_lists() else None,
		"payment_terms": terms if terms and frappe.db.exists("Payment Terms Template", terms) else None,
		"sales_team": [{"sales_person": sales_person, "allocated_percentage": 100}],
	}).insert()
	# Same as website sign-up: saved afterwards so no extra Contact is created.
	frappe.db.set_value(
		"Customer", doc.name, {"email_id": email, "mobile_no": phone or None}, update_modified=False
	)

	shipping = as_dict(data.get("shipping_address"))
	billing = as_dict(data.get("billing_address"))
	if shipping:
		make_address(doc.name, shipping, "Shipping", 1)
	if billing:
		make_address(doc.name, billing, "Billing", 1)
	return doc.name, True
