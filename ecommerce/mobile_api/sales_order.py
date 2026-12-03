import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, nowdate
from frappe.utils.synchronization import filelock

from ecommerce.mobile_api.customer import make_address, require_customer_address
from ecommerce.mobile_api.utils import (
	APP_COMPANY,
	DEFAULT_PRICE_LIST,
	as_dict,
	as_list,
	customers_of,
	get_company,
	get_warehouse,
	price_map,
	report_errors,
	require_customer,
	require_sales_person,
	text,
)

MAX_ROWS = 1000


# --- placing an order -------------------------------------------------------

@frappe.whitelist(methods=["POST"])
@report_errors
def create_or_update_sales_order(**kwargs):
	sales_person = require_sales_person()
	with one_at_a_time(sales_person):
		name = place_order(frappe._dict(kwargs), sales_person)
		frappe.db.commit()
	# The app's receipt reads the number from the top level of the reply.
	frappe.response["name"] = name
	return {"status": "success", "name": name, "message": _("Order {0} was placed.").format(name)}


def one_at_a_time(sales_person):
	"""Two sends of the same order must not both be saved."""
	return filelock(f"dollarbasket_app_{frappe.scrub(sales_person)}", timeout=30)


def place_order(data, sales_person):
	frappe.db.commit()  # see what the previous request saved
	customer = require_customer(text(data.get("customer")), sales_person)
	submitted_at = _datetime(data.get("submit_datetime"))
	draft_id = text(data.get("app_draft_id"))

	# After a lost reply the app sends the same order again with the same time.
	if submitted_at:
		existing = frappe.db.get_value(
			"Sales Order",
			{
				"customer": customer,
				"submit_datetime": submitted_at,
				"from_app": 1,
				"custom_customer_sales_representative": sales_person,
			},
			"name",
		)
		if existing:
			_delete_draft(draft_id, sales_person)
			return existing

	company = get_company()
	order = frappe.new_doc("Sales Order")
	order.update({
		"customer": customer,
		"company": company,
		"order_type": "Sales",
		"transaction_date": nowdate(),
		"delivery_date": getdate(add_days(nowdate(), 7)),
		"custom_customer_sales_representative": sales_person,
		"from_app": 1,
		"order_status": "Pending",
		"submit_datetime": submitted_at,
		"customer_ip": text(data.get("client_ip")) or None,
		"customer_lat__long": ", ".join(
			p for p in (text(data.get("client_latitude")), text(data.get("client_longitude"))) if p
		) or None,
		"custom_notes": text(data.get("notes")) or None,
		"customer_details": text(data.get("customer_details")) or None,
	})
	payment = text(data.get("payment_method"))
	if payment and frappe.db.exists("Mode of Payment", payment):
		order.custom_mode_of_payment = payment
	shipping_method = text(data.get("delivery_description"))
	if shipping_method in (order.meta.get_field("custom_shipping_method").options or "").split("\n"):
		order.custom_shipping_method = shipping_method

	order.shipping_address_name = _address(customer, data, "shipping")
	order.customer_address = _address(customer, data, "billing")
	_fill(order, customer, company, as_list(data.get("items")), sales_person)
	order.insert()
	order.submit()
	_delete_draft(draft_id, sales_person)
	return order.name


def _datetime(value):
	try:
		return get_datetime(text(value)) if text(value) else None
	except Exception:
		return None


def _address(customer, data, kind):
	address = text(data.get(f"{kind}_address_id"))
	if address and not address.startswith("local_"):
		require_customer_address(customer, address)
		return address
	details = as_dict(data.get(f"{kind}_address"))
	return make_address(customer, details, kind).name if details else None


def _fill(doc, customer, company, items, sales_person):
	"""Items, prices and currency, shared by orders and drafts."""
	if not items:
		frappe.throw(_("The order has no items."))
	price_list = frappe.db.get_value("Customer", customer, "default_price_list") or DEFAULT_PRICE_LIST
	currency = frappe.get_cached_value("Company", company, "default_currency")
	doc.update({
		"selling_price_list": price_list,
		"currency": currency,
		"price_list_currency": currency,
		"conversion_rate": 1.0,
		"plc_conversion_rate": 1.0,
		"ignore_pricing_rule": 1,
	})
	is_order = doc.doctype == "Sales Order"
	warehouse = get_warehouse(company) if is_order else None
	if warehouse:
		doc.set_warehouse = warehouse

	prices, _units = price_map([text(as_dict(row).get("item_code")) for row in items])
	for row in items:
		row = as_dict(row)
		code, qty, rate = text(row.get("item_code")), flt(row.get("qty")), flt(row.get("rate"))
		item = frappe.db.get_value("Item", code, ["disabled", "is_sales_item"], as_dict=True)
		if not item or item.disabled or not item.is_sales_item:
			frappe.throw(_("Product {0} is not available.").format(code))
		if qty <= 0:
			frappe.throw(_("The quantity of {0} must be more than zero.").format(code))
		if rate <= 0 or code not in prices:
			frappe.throw(_("Product {0} has no price.").format(code))
		line = {
			"item_code": code,
			"qty": qty,
			"rate": rate,
			"price_list_rate": prices[code].get(price_list) or rate,
		}
		if is_order:
			line.update({"warehouse": warehouse, "delivery_date": doc.delivery_date})
		doc.append("items", line)
	if is_order:
		doc.set("sales_team", [{"sales_person": sales_person, "allocated_percentage": 100}])


# --- drafts -----------------------------------------------------------------
# Drafts are draft Quotations. They must never be draft Sales Orders: the
# website uses a customer's newest draft Sales Order as that customer's cart.

def _draft_key(draft_id, sales_person):
	return f"DollarBasket app draft {draft_id} / {sales_person}"


def _find_draft(draft_id, sales_person):
	if not draft_id:
		return None
	for name in frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "Quotation",
			"comment_type": "Info",
			"subject": _draft_key(draft_id, sales_person),
		},
		pluck="reference_name",
	):
		if frappe.db.get_value("Quotation", name, "docstatus") == 0:
			return name
	return None


def _delete_draft(draft_id, sales_person):
	name = _find_draft(draft_id, sales_person)
	if name:
		frappe.delete_doc("Quotation", name, ignore_permissions=True, force=True)
	return name


@frappe.whitelist(methods=["POST"])
@report_errors
def save_app_draft(**kwargs):
	sales_person = require_sales_person()
	with one_at_a_time(sales_person):
		name = _save_draft(frappe._dict(kwargs), sales_person)
		frappe.db.commit()
	return {"status": "success", "name": name}


def _save_draft(data, sales_person):
	frappe.db.commit()  # see what the previous request saved
	draft_id = text(data.get("draft_id"))
	if not draft_id:
		frappe.throw(_("The draft has no ID."))
	customer = require_customer(text(data.get("customer")), sales_person)
	company = get_company()
	existing = _find_draft(draft_id, sales_person)
	doc = frappe.get_doc("Quotation", existing) if existing else frappe.new_doc("Quotation")
	doc.update({
		"quotation_to": "Customer",
		"party_name": customer,
		"company": company,
		"order_type": "Sales",
		"transaction_date": nowdate(),
		"valid_till": None,
		"payment_schedule": [],
		"items": [],
	})
	_fill(doc, customer, company, as_list(data.get("items")), sales_person)
	doc.save()
	if not existing:
		_comment(doc.name, "Info", _draft_key(draft_id, sales_person), "Draft from the DollarBasket app")
	_set_draft_note(doc.name, data)
	return doc.name


def _comment(quotation, comment_type, subject, content):
	frappe.get_doc({
		"doctype": "Comment",
		"comment_type": comment_type,
		"reference_doctype": "Quotation",
		"reference_name": quotation,
		"subject": subject,
		"content": content,
	}).insert(ignore_permissions=True)


def _set_draft_note(quotation, data):
	parts = [text(data.get(k)) for k in ("label", "notes", "customer_details")]
	note = frappe.utils.escape_html("\n".join(p for p in parts if p)).replace("\n", "<br>")
	subject = "App draft note"
	name = frappe.db.get_value(
		"Comment", {"reference_doctype": "Quotation", "reference_name": quotation, "subject": subject}
	)
	if name:
		frappe.db.set_value("Comment", name, "content", note)
	elif note:
		_comment(quotation, "Comment", subject, note)


@frappe.whitelist(methods=["POST"])
@report_errors
def delete_app_draft(**kwargs):
	sales_person = require_sales_person()
	with one_at_a_time(sales_person):
		_delete_draft(text(kwargs.get("draft_id")), sales_person)
		frappe.db.commit()
	return {"status": "success"}


# --- reading ----------------------------------------------------------------

def documents_of(doctype, sales_person, conditions="", values=None, limit=MAX_ROWS):
	"""Documents of this sales person, or of a customer assigned to them, newest first."""
	own = "or d.custom_customer_sales_representative = %(sp)s" if doctype == "Sales Order" else ""
	return frappe.db.sql_list(
		f"""select d.name from `tab{doctype}` d
		where (
			d.customer in %(customers)s {own}
			or exists (
				select 1 from `tabSales Team` t
				where t.parenttype = %(doctype)s and t.parent = d.name and t.sales_person = %(sp)s
			)
		) {conditions}
		order by d.creation desc {f"limit {cint(limit)}" if limit else ""}""",
		{
			"sp": sales_person,
			"doctype": doctype,
			"customers": list(customers_of(sales_person)) or [""],
			**(values or {}),
		},
	)


def document_rows(doctype, names):
	if not names:
		return []
	order = doctype == "Sales Order"
	fields = [
		"name", "customer", "customer_name", "grand_total", "currency", "docstatus", "status", "creation",
		"modified", "owner",
	]
	fields += (
		["transaction_date", "delivery_date", "order_type", "from_app", "custom_mode_of_payment"]
		if order
		else ["posting_date", "due_date"]
	)
	rows = frappe.get_all(
		doctype, filters={"name": ["in", names]}, fields=fields, order_by="creation desc", limit_page_length=0
	)
	item_fields = [
		"parent", "name", "item_code", "item_name", "description", "qty", "rate", "amount", "uom", "warehouse",
		"idx", "image", "item_group", "brand", "delivery_date" if order else "sales_order",
	]
	items = {}
	for row in frappe.get_all(
		f"{doctype} Item",
		filters={"parenttype": doctype, "parent": ["in", names]},
		fields=item_fields,
		order_by="idx asc",
		limit_page_length=0,
	):
		items.setdefault(row.parent, []).append(row)
	codes = {row.item_code for group in items.values() for row in group if row.item_code}
	packs = dict(
		frappe.get_all(
			"Item",
			filters={"name": ["in", list(codes) or [""]]},
			fields=["name", "custom_case_pack"],
			as_list=True,
			limit_page_length=0,
		)
	)
	customers = {
		c.name: c
		for c in frappe.get_all(
			"Customer",
			filters={"name": ["in", list({r.customer for r in rows}) or [""]]},
			fields=["name", "custom_email_address", "email_id", "custom_phone_number", "mobile_no", "custom_company_name"],
			limit_page_length=0,
		)
	}
	return [_document(r, items.get(r.name, []), packs, customers.get(r.customer) or frappe._dict()) for r in rows]


def _document(d, items, packs, c):
	return {
		"name": d.name,
		"customer": d.customer,
		"customer_name": d.customer_name,
		"company": APP_COMPANY,
		"grand_total": flt(d.grand_total),
		"currency": d.currency,
		"docstatus": d.docstatus,
		"status": d.status,
		"status_label": d.status,
		"transaction_date": text(d.get("transaction_date") or d.get("posting_date")),
		"delivery_date": text(d.get("delivery_date") or d.get("due_date")),
		"order_type": d.get("order_type"),
		"product_type": "Regular",
		"mode_of_payment": d.get("custom_mode_of_payment"),
		"from_app": cint(d.get("from_app")),
		"creation": str(d.creation),
		"modified": str(d.modified),
		"owner": d.owner,
		"item_count": len(items),
		"customer_email": c.get("custom_email_address") or c.get("email_id"),
		"customer_phone": c.get("custom_phone_number") or c.get("mobile_no"),
		"customer_company": c.get("custom_company_name"),
		"account_number": d.customer,
		"against_sales_order": next((i.sales_order for i in items if i.get("sales_order")), None),
		"items": [
			{
				"name": i.name,
				"item_code": i.item_code or "",
				"item_name": i.item_name or "",
				"description": i.description,
				"qty": flt(i.qty),
				"rate": flt(i.rate),
				"amount": flt(i.amount),
				"uom": i.uom,
				"warehouse": i.warehouse,
				"delivery_date": str(i.delivery_date) if i.get("delivery_date") else None,
				"idx": i.idx,
				"image": i.image,
				"item_group": i.item_group,
				"brand": i.brand,
				"case_pack": packs.get(i.item_code),
			}
			for i in items
		],
	}


@frappe.whitelist()
def get_sales_person_orders(company=None, customer=None):
	"""Placed and cancelled orders. A customer's website cart (a draft) is not an order."""
	sales_person = require_sales_person()
	conditions, values = "and d.docstatus > 0", {}
	if customer:
		conditions += " and d.customer = %(customer)s"
		values["customer"] = customer
	data = document_rows("Sales Order", documents_of("Sales Order", sales_person, conditions, values))
	placed = [d for d in data if d["docstatus"] == 1]
	return {
		"status": "success",
		"sales_person": sales_person,
		"data": data,
		"statistics": {
			"total_orders": len(data),
			"draft_orders": 0,
			"submitted_orders": len(placed),
			"cancelled_orders": len(data) - len(placed),
			"total_value": sum(d["grand_total"] for d in placed),
		},
	}


@frappe.whitelist()
def get_panding_payments():
	"""Unpaid invoices. ``grand_total`` is what is still owed (the app adds it up as "due")."""
	sales_person = require_sales_person()
	names = documents_of(
		"Sales Invoice", sales_person, "and d.docstatus = 1 and d.is_return = 0 and d.outstanding_amount > 0"
	)
	data = document_rows("Sales Invoice", names)
	owed = dict(
		frappe.get_all(
			"Sales Invoice",
			filters={"name": ["in", names or [""]]},
			fields=["name", "outstanding_amount"],
			as_list=True,
			limit_page_length=0,
		)
	)
	for row in data:
		row["grand_total"] = flt(owed.get(row["name"]))
	return {"status": "success", "data": data}


@frappe.whitelist()
def get_submit_payments():
	sales_person = require_sales_person()
	names = documents_of("Sales Invoice", sales_person, "and d.docstatus = 1")
	return {"status": "success", "data": document_rows("Sales Invoice", names)}
