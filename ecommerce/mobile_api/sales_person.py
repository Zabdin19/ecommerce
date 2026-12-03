import json

import frappe

from ecommerce.mobile_api.utils import (
	APP_COMPANY,
	as_dict,
	find_sales_person,
	price_lists,
	report_errors,
	require_sales_person,
	text,
)

SCREENS = (
	"show_categorywise_details",
	"show_catalog_screen",
	"show_database_management_screen",
	"show_submit_invoice_screen",
	"show_local_order_screen",
	"show_sales_order_screen",
	"show_tag_screen",
)


@frappe.whitelist()
def check_current_user_is_sales_person():
	employee, sales_person = find_sales_person()
	result = {
		"status": "success",
		"user": frappe.session.user,
		"is_employee": bool(employee),
		"is_sales_person": bool(sales_person),
		"employee": None,
		"sales_person": None,
		**dict.fromkeys(SCREENS, bool(sales_person)),
	}
	if employee:
		result["employee"] = {
			"id": employee.name,
			"name": employee.employee_name,
			"email": frappe.session.user,
			"phone": employee.cell_number,
			"company": APP_COMPANY,
		}
	if sales_person:
		result["sales_person"] = {
			"id": sales_person.name,
			"name": sales_person.sales_person_name,
			"employee": sales_person.employee,
			"parent_sales_person": sales_person.parent_sales_person,
			"allocated_price_lables": price_lists(),
		}
	else:
		result["message"] = "This user is not set up as a sales person."
	return result


# DollarBasket has no list of approved devices, so any phone can be used by
# someone who is still an active sales person. Disabling that person's Sales
# Person or Employee record also signs their phone out.

@frappe.whitelist()
def check_device_registration(deviceId=None, device_model=None, device_os=None):
	return _device_status()


@frappe.whitelist()
def check_device_active(deviceId=None):
	return _device_status()


def _device_status():
	if find_sales_person()[1]:
		return {"success": True, "message": ""}
	return {"success": False, "message": "This user is not set up as a sales person."}


@frappe.whitelist(methods=["POST"])
@report_errors
def create_user_login_log(**kwargs):
	require_sales_person()
	data = as_dict(kwargs.get("data"))
	log = frappe.get_doc({
		"doctype": "Activity Log",
		"subject": "Signed in to the DollarBasket app",
		"user": frappe.session.user,
		"full_name": frappe.utils.get_fullname(frappe.session.user),
		"status": "Success",
		"content": json.dumps({
			key: text(data.get(key))[:140]
			for key in (
				"login_time", "timezone", "ip_address", "device_model", "device_os",
				"app_version", "latitude", "longitude",
			)
		}),
	}).insert(ignore_permissions=True)
	return {"status": "success", "name": log.name}
