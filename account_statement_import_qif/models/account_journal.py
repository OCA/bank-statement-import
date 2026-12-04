# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import fields, models


class AccountJournal(models.Model):
    _inherit = "account.journal"

    def _get_bank_statements_available_import_formats(self):
        res = super()._get_bank_statements_available_import_formats()
        res.append("qif")
        return res

    qif_date_format = fields.Selection(
        selection=[
            ("auto", "Auto-detect"),
            ("dayfirst", "DD/MM/YYYY (Day first)"),
        ],
        string="QIF Date Format",
        default="auto",
        required=True,
        help="Specify how dates are parsed in QIF files for this journal:\n"
        "- Auto-detect: Legacy parser behavior.\n"
        "- Day first: Enforces DD/MM/YYYY interpretation.",
    )
