"""Estimates backend — a FastAPI server for the Aurora "Estimates" prototype.

This package mirrors the data model and business logic of the single-file HTML
prototype (``Estimates.html``). Every seam the prototype named as a data
constant — PRODUCTS, PROPOSALS, USERS, PERM_GROUPS, COMPANY_TAX, CATALOG_SETTINGS
and the rest — is a table or config record here, and the pricing/tax/profit
maths is a faithful port of ``pricingTotals`` / ``profitTotals``.
"""

__version__ = "1.0.0"
