import frappe
from frappe.utils import strip_html

from ecommerce.mobile_api.customer import make_address, make_customer
from ecommerce.mobile_api.sales_order import one_at_a_time, place_order
from ecommerce.mobile_api.utils import (
	as_dict,
	as_list,
	report_errors,
	require_customer,
	require_sales_person,
	text,
)


@frappe.whitelist(methods=["POST"])
@report_errors
def sync_offline_bundle(**kwargs):
	"""Save what one customer's offline work produced: customer, then addresses, then order."""
	sales_person = require_sales_person()
	with one_at_a_time(sales_person):
		return _sync(frappe._dict(kwargs), sales_person)


def _sync(data, sales_person):
	frappe.db.commit()  # see what the previous request saved
	sent_id = text(data.get("customer"))
	payload = as_dict(data.get("customer_payload"))
	created = False
	if payload:
		customer, created = make_customer(payload, sales_person)
	else:
		customer = require_customer(sent_id, sales_person)

	address_map = {}
	for row in as_list(data.get("addresses")):
		row = as_dict(row)
		details = as_dict(row.get("address")) or row
		doc = make_address(
			customer, details, row.get("address_type") or details.get("address_type"), row.get("is_default")
		)
		local_id = text(row.get("local_address_id") or row.get("local_id") or row.get("id"))
		if local_id:
			address_map[local_id] = doc.name
	frappe.db.commit()

	result = {
		"status": "success",
		"customer_id": customer,
		"customer_created": created,
		"local_customer_id": sent_id if sent_id.startswith("local_") else None,
		"address_map": address_map,
		"order": None,
		"order_error": None,
	}
	order = as_dict(data.get("order"))
	if order:
		order.customer = customer
		for field in ("shipping_address_id", "billing_address_id"):
			order[field] = address_map.get(order.get(field), order.get(field))
		try:
			result["order"] = {"name": place_order(order, sales_person)}
			frappe.db.commit()
		except frappe.ValidationError as e:
			# The customer and addresses are saved; only the order was refused.
			frappe.db.rollback()
			frappe.clear_messages()
			result.update({"status": "partial", "order_error": strip_html(str(e))})
	return result
