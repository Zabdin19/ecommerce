import frappe

from ecommerce.mobile_api.utils import APP_COMPANY, require_sales_person


@frappe.whitelist()
def get_tag_info():
	"""A plain list: one entry per product tag that has products."""
	require_sales_person()
	products = {}
	for tag, item in frappe.db.sql(
		"""select t.tag, i.name from `tabProduct Tags` t join `tabItem` i on i.name = t.parent
			where t.parenttype = 'Item' and i.disabled = 0 and i.is_sales_item = 1 and ifnull(t.tag, '') != ''
		union
		select i.product_tag, i.name from `tabItem` i
			where i.disabled = 0 and i.is_sales_item = 1 and ifnull(i.product_tag, '') != ''"""
	):
		products.setdefault(tag, []).append(item)

	tags = frappe.get_all("Product Tag", fields=["name", "tag_name"], order_by="tag_name asc", limit_page_length=0)
	return [
		{
			"name": tag.tag_name or tag.name,
			"description": tag.tag_name or "",
			"company": APP_COMPANY,
			"product_type": "Regular",
			"image": None,
			"products": sorted(products[tag.name]),
			"rank": rank,
		}
		for rank, tag in enumerate((t for t in tags if t.name in products), start=1)
	]
