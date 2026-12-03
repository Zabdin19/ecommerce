import frappe

from ecommerce.mobile_api.utils import APP_COMPANY, file_url, get_company, require_sales_person, text


@frappe.whitelist()
def get_all_categories(company=None):
	require_sales_person()
	categories = frappe.get_all(
		"Product Category",
		filters={"company": get_company()},
		fields=["name", "title", "category_image", "app_ranking"],
		order_by="title asc",
		limit_page_length=0,
	)
	listed = {}
	for row in frappe.get_all(
		"SubCategories",
		filters={"parenttype": "Product Category"},
		fields=["parent", "product_subcategory"],
		order_by="idx asc",
		limit_page_length=0,
	):
		listed.setdefault(row.parent, []).append(row.product_subcategory)

	# A category with no subcategory list of its own shows the ones its products use.
	used = {}
	for category, subcategory in frappe.db.sql(
		"""select distinct c.product_category, i.custom_sub_category
		from `tabProduct Categoris` c join `tabItem` i on i.name = c.parent
		where c.parenttype = 'Item' and i.disabled = 0 and i.is_sales_item = 1
			and ifnull(i.custom_sub_category, '') != ''"""
	):
		used.setdefault(category, []).append(subcategory)

	subcategories = {
		row.name: row
		for row in frappe.get_all(
			"Product Subcategory", fields=["name", "title", "image", "app_ranking"], limit_page_length=0
		)
	}

	def sub_rows(category):
		rows = [subcategories[s] for s in listed.get(category) or used.get(category, []) if s in subcategories]
		if category not in listed:
			rows.sort(key=lambda s: text(s.title))
		return [
			{"id": s.name, "name": text(s.title), "image": file_url(s.image) or "", "app_ranking": s.app_ranking}
			for s in rows
		]

	return {
		"status": "success",
		"data": [
			{
				"id": c.name,
				"title": c.title,
				"category_image": c.category_image or "",
				"category_image_url": file_url(c.category_image) or "",
				"company": APP_COMPANY,
				"app_ranking": c.app_ranking,
				"subcategories": sub_rows(c.name),
			}
			for c in categories
		],
	}
