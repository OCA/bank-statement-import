# Copyright 2026 Bernat Obrador(APSL-Nagarro)<bernat.obrador@nagarro.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
{
    "name": "Online Bank Statements: Enable Banking",
    "version": "19.0.1.0.0",
    "category": "Account",
    "website": "https://github.com/OCA/bank-statement-import",
    "author": "APSL-Nagarro, Odoo Community Association (OCA)",
    "license": "AGPL-3",
    "development_status": "Beta",
    "depends": ["account_statement_import_online"],
    "external_dependencies": {"python": ["PyJWT", "cryptography", "requests", "pytz"]},
    "data": [
        "security/ir.model.access.csv",
        "wizards/enable_banking_select_bank.xml",
        "views/online_bank_statement_provider.xml",
        "views/enable_banking_application.xml",
        "security/enable_banking_rules.xml",
        "data/ir_cron.xml",
        "views/res_company.xml",
    ],
    "installable": True,
}
