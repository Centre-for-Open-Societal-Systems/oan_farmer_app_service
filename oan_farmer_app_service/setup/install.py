"""Roles and settings this app needs on every site, created on install and on every migrate."""

import frappe

from oan_farmer_app_service.api.upstream import SETTINGS_DOCTYPE
from oan_farmer_app_service.farmer_app.doctype.oan_farmer_app_settings.oan_farmer_app_settings import (
	MARKET_DEFAULTS,
)
from oan_farmer_app_service.setup.integration_admin import ensure_role as ensure_integration_admin_role

# Given to whoever signs in with a national ID (eSignet): the `beneficiary` `OAN IAM Service`
# row names it as its default role (helm/oan-farmer-app-service/values.yaml). No Desk.
FARMER_ROLE = "OAN Farmer"

ROLES = [(FARMER_ROLE, 0)]


def after_install():
	ensure_roles()
	ensure_settings()
	ensure_integration_admin_role()


def after_migrate():
	ensure_roles()
	ensure_settings()
	ensure_integration_admin_role()


def ensure_roles():
	for role, desk_access in ROLES:
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": desk_access}).insert(
				ignore_permissions=True
			)


def ensure_settings():
	"""Store the market sync defaults for every field the settings has no value for.

	A Single stores nothing until it is saved, and the scheduler reads an unstored check as 0: the market
	price sync stayed off on a site where nobody had saved the form. A field that has a value, even 0, is
	left alone.
	"""
	stored = frappe.db.get_singles_dict(SETTINGS_DOCTYPE)
	for field, default in MARKET_DEFAULTS.items():
		if field not in stored:
			frappe.db.set_single_value(SETTINGS_DOCTYPE, field, default)
