import frappe
from frappe.utils import add_months, flt, get_first_day, getdate, nowdate

from ecommerce.mobile_api.sales_order import documents_of
from ecommerce.mobile_api.utils import require_sales_person

NO_CATEGORY = "Other"


def _year():
	"""(fiscal year name or None, first day) of the current sales year."""
	today = nowdate()
	row = frappe.db.get_value(
		"Fiscal Year",
		{"year_start_date": ["<=", today], "year_end_date": [">=", today], "disabled": 0},
		["name", "year_start_date"],
		as_dict=True,
	)
	if row:
		return row.name, get_first_day(row.year_start_date)
	return None, getdate(f"{getdate(today).year}-01-01")


def _months(start):
	return [get_first_day(add_months(start, i)) for i in range(12)]


def _targets(sales_person, fiscal_year):
	"""Yearly goals from the Sales Person record."""
	if not fiscal_year:
		return []
	return frappe.get_all(
		"Target Detail",
		filters={"parenttype": "Sales Person", "parent": sales_person, "fiscal_year": fiscal_year},
		fields=["target_amount", "target_qty", "distribution_id"],
	)


def _share(distribution, month):
	"""Part of a yearly goal that belongs to one month."""
	if distribution:
		share = frappe.db.get_value(
			"Monthly Distribution Percentage",
			{"parent": distribution, "month": month.strftime("%B")},
			"percentage_allocation",
		)
		if share is not None:
			return flt(share) / 100
	return 1 / 12


def _lines(sales_person, start):
	"""Every product line this sales person sold this year, from placed orders."""
	names = documents_of(
		"Sales Order",
		sales_person,
		"and d.docstatus = 1 and d.transaction_date >= %(start)s and d.transaction_date < %(end)s",
		{"start": start, "end": add_months(start, 12)},
		limit=None,
	)
	if not names:
		return []
	return frappe.db.sql(
		"""select o.transaction_date, i.item_code, i.item_name, i.base_net_amount as amount,
			p.custom_sub_category as subcategory, p.sub_category_name as subcategory_name,
			(select c.product_category from `tabProduct Categoris` c
				where c.parenttype = 'Item' and c.parent = i.item_code order by c.idx limit 1) as category
		from `tabSales Order Item` i
		join `tabSales Order` o on o.name = i.parent
		left join `tabItem` p on p.name = i.item_code
		where i.parent in %s""",
		(names,),
		as_dict=True,
	)


@frappe.whitelist()
def get_monthly_data(company=None, product_type=None):
	sales_person = require_sales_person()
	fiscal_year, start = _year()
	months = _months(start)
	targets = _targets(sales_person, fiscal_year)
	achieved = dict.fromkeys(months, 0.0)
	for line in _lines(sales_person, start):
		achieved[get_first_day(line.transaction_date)] += flt(line.amount)

	def goal(field):
		return [round(sum(flt(t[field]) * _share(t.distribution_id, m) for t in targets), 2) for m in months]

	return {
		"months": [m.strftime("%B") for m in months],
		"actualData": [round(achieved[m], 2) for m in months],
		"targetData": goal("target_amount"),
		"targetQtyData": goal("target_qty"),
	}


@frappe.whitelist()
def get_category_wise_monthly_data(company=None, product_type=None):
	"""Sales by month, category, subcategory and product.

	DollarBasket sets goals per sales person, not per category, so goals are 0 here.
	"""
	sales_person = require_sales_person()
	fiscal_year, start = _year()
	titles = dict(
		frappe.get_all("Product Category", fields=["name", "title"], as_list=True, limit_page_length=0)
	)
	tree = {}
	for line in _lines(sales_person, start):
		subs = tree.setdefault((get_first_day(line.transaction_date), line.category or ""), {})
		sub = subs.setdefault(line.subcategory or "", {"name": line.subcategory_name or NO_CATEGORY, "items": {}})
		item = sub["items"].setdefault(line.item_code, {"name": line.item_name, "amount": 0.0})
		item["amount"] += flt(line.amount)

	def entry(amount, labels):
		return {**labels, "Target Amount": 0, "Target Qty": 0, "Achieved Amount": round(amount, 2)}

	out = []
	for (month, category), subs in sorted(tree.items()):
		sub_rows, total = [], 0.0
		for code, sub in subs.items():
			sub_total = sum(i["amount"] for i in sub["items"].values())
			total += sub_total
			sub_rows.append({
				**entry(sub_total, {"Product Subcategory": code, "Subcategory Name": sub["name"]}),
				"items": [
					entry(i["amount"], {"Item Code": item_code, "Item Name": i["name"]})
					for item_code, i in sub["items"].items()
				],
			})
		labels = {
			"Sales Person": sales_person,
			"Month": month.strftime("%B"),
			"Fiscal Year": fiscal_year or str(start.year),
			"Level": "Category",
			"Product Category": category,
			"Category Name": titles.get(category) or NO_CATEGORY,
		}
		out.append({**entry(total, labels), "Variance": round(total, 2), "subcategories": sub_rows})
	return out
