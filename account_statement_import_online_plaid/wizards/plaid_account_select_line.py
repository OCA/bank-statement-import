# Copyright 2026 Binhex - Carlos R. Rodriguez.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import api, fields, models


class PlaidAccountSelectLine(models.TransientModel):
    _name = "plaid.account.select.line"
    _description = "Plaid Account to Select for a Provider"

    provider_id = fields.Many2one(
        "online.bank.statement.provider", required=True, ondelete="cascade"
    )
    plaid_account_id = fields.Char(required=True)
    name = fields.Char()
    mask = fields.Char(string="Last Digits")
    account_type = fields.Char(string="Type")
    subtype = fields.Char()

    @api.depends("name", "mask")
    def _compute_display_name(self):
        for line in self:
            line.display_name = " ••".join(filter(None, [line.name, line.mask]))

    def action_select(self):
        self.ensure_one()
        self.provider_id.plaid_account_id = self.plaid_account_id
        return {"type": "ir.actions.act_window_close"}
