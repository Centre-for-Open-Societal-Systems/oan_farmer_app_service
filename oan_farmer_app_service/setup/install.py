"""Roles and settings this app needs on every site, created on install and on every migrate."""

import frappe

from oan_farmer_app_service.api.upstream import SETTINGS_DOCTYPE

# Given to whoever signs in with a national ID (eSignet): the `beneficiary` `OAN IAM Service`
# row names it as its default role (helm/oan-farmer-app-service/values.yaml). No Desk.
FARMER_ROLE = "OAN Farmer"

ROLES = [(FARMER_ROLE, 0)]


def after_install():
	ensure_roles()
	ensure_settings()


def after_migrate():
	ensure_roles()
	ensure_settings()


def ensure_roles():
	for role, desk_access in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": desk_access}).insert(
				ignore_permissions=True
			)


def ensure_settings():
	"""Save OAN Farmer App Settings once, so the defaults in its JSON are stored.

	A Single that was never saved has no stored values, and the scheduler reads its checks as 0: the
	market price sync stayed off on a new site until someone saved the form. Once saved, the values
	are the site's own and are left alone.
	"""
	if frappe.db.exists("Singles", {"doctype": SETTINGS_DOCTYPE}):
		return
	frappe.new_doc(SETTINGS_DOCTYPE).save(ignore_permissions=True)
