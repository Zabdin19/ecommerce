import frappe
from frappe.utils import cint

from ecommerce.mobile_api.utils import (
	APP_COMPANY,
	file_url,
	get_company,
	or_none,
	price_map,
	require_sales_person,
	sellable_stock,
)

FIELDS = [
	"name", "item_name", "custom_short_description", "description", "stock_uom", "brand", "image",
	"custom_case_pack", "custom_sub_category", "sub_category_name", "custom_coming_soon", "custom_new_arrivals",
	"available_stock", "threshold_stock", "set_threshold", "custom_case_per_pallet", "custom_carton_upc",
	"custom_cbm", "custom_package_width_inch", "custom_package_height_inch", "custom_package_length_inch",
	"custom_weight_lbs", "custom_pallet_hi", "custom_pallet_ti", "application_ranking", "tag_color", "tag_name",
	"custom_case_trucking", "custom_upc", "po_qty", "eta", "disabled_in_app",
]


def _children(doctype, fields, order_by="idx asc"):
	out = {}
	for row in frappe.get_all(
		doctype, filters={"parenttype": "Item"}, fields=["parent", *fields], order_by=order_by, limit_page_length=0
	):
		out.setdefault(row.parent, []).append(row)
	return out


@frappe.whitelist()
def get_all_products_with_price_levels(company=None, category=None, subcategory=None, product_ids=None):
	require_sales_person()
	filters = {"disabled": 0, "is_sales_item": 1, "has_variants": 0, "hide": 0, "company": get_company()}
	if subcategory:
		filters["custom_sub_category"] = subcategory
	if product_ids:
		filters["name"] = ["in", [p.strip() for p in str(product_ids).split(",") if p.strip()] or [""]]

	categories = _children("Product Categoris", ["product_category"])
	items = frappe.get_all("Item", filters=filters, fields=FIELDS, order_by="item_name asc", limit_page_length=0)
	if category:
		items = [i for i in items if any(c.product_category == category for c in categories.get(i.name, []))]

	images = _children("Product Images", ["image"], "list_index asc, idx asc")
	tags = _children("Product Tags", ["color", "name1", "idx"])
	related = _children("Recommended Products", ["product_name"])
	prices, units = price_map()

	return {
		"status": "success",
		"data": [
			_product(
				item,
				prices.get(item.name, {}),
				units.get(item.name),
				categories.get(item.name, []),
				images.get(item.name, []),
				tags.get(item.name, []),
				related.get(item.name, []),
			)
			for item in items
		],
	}


def _product(item, prices, unit, categories, images, tags, related):
	# The website does not let anyone order a product that has no price. In the
	# app that means "out of stock": otherwise it could be sold for 0.
	stock = max(0, sellable_stock(item)) if prices else 0
	main = file_url(item.image)
	gallery = list(dict.fromkeys(u for u in [main, *(file_url(i.image) for i in images)] if u))
	return {
		"id": item.name,
		"sku": item.name,
		"name": item.item_name or item.name,
		"short_description": item.custom_short_description,
		"description": item.description,
		"type": "Regular",
		"unit": unit or item.stock_uom,
		"case_pack": or_none(item.custom_case_pack),
		"brand": item.brand,
		"sub_category": item.custom_sub_category,
		"sub_category_name": item.sub_category_name,
		"company": APP_COMPANY,
		"coming_soon": cint(item.custom_coming_soon),
		"new_arrivals": cint(item.custom_new_arrivals),
		"stock": stock,
		"stock_status": "in_stock" if stock > 0 else "out_of_stock",
		"price_levels": prices,
		"categories": [c.product_category for c in categories if c.product_category],
		"image_url": main or (gallery[0] if gallery else None),
		"images": gallery,
		"case_per_pallet": or_none(item.custom_case_per_pallet),
		"carton_upc": or_none(item.custom_carton_upc),
		"cbm": or_none(item.custom_cbm),
		"package_width_inches": or_none(item.custom_package_width_inch),
		"package_height_inches": or_none(item.custom_package_height_inch),
		"package_length_inches": or_none(item.custom_package_length_inch),
		"weight_lbs": or_none(item.custom_weight_lbs),
		"pallet_hi": or_none(item.custom_pallet_hi),
		"pallet_ti": or_none(item.custom_pallet_ti),
		"app_ranking": cint(item.application_ranking),
		"tag_color": item.tag_color,
		"tag_name": item.tag_name,
		"related_products": [r.product_name for r in related if r.product_name],
		"case_trucking": or_none(item.custom_case_trucking),
		"item_upc": or_none(item.custom_upc),
		"po_qty": or_none(item.po_qty),
		"eta": str(item.eta) if item.eta else None,
		"product_tags": [{"color": t.color or "", "name1": t.name1 or "", "idx": cint(t.idx)} for t in tags],
		"disabled_in_app": cint(item.disabled_in_app),
	}
