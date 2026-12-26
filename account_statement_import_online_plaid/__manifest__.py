# Copyright 2024 Binhex - Adasat Torres de León.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
{
    "name": "Online Bank Statements: plaid.com",
    "version": "18.0.1.0.1",
    "category": "Account",
    "website": "https://github.com/OCA/bank-statement-import",
    "author": "Binhex, Odoo Community Association (OCA)",
    "license": "AGPL-3",
    "installable": True,
    "depends": ["account_statement_import_online"],
    "data": [
        "security/ir.model.access.csv",
        "views/online_bank_statement_provider.xml",
        "wizards/plaid_account_select_line_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "/account_statement_import_online_plaid/static/src/**/*.js",
        ],
    },
    "external_dependencies": {
        "python": ["plaid-python<48"],
    },
}
