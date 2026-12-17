# Copyright 2026 Bernat Obrador(APSL-Nagarro)<bernat.obrador@nagarro.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import fields, models
from odoo.exceptions import UserError


class EnableBankingSelectBank(models.TransientModel):
    _name = "enable.banking.select.bank"
    _description = "Select Enable Banking institution"

    provider_id = fields.Many2one(
        "online.bank.statement.provider",
        required=True,
        readonly=True,
        ondelete="cascade",
    )
    line_ids = fields.One2many("enable.banking.select.bank.line", "wizard_id")
    bank_id = fields.Many2one(
        "enable.banking.select.bank.line",
        required=False,
        domain="[('wizard_id', '=', id)]",
    )

    def action_connect(self):
        self.ensure_one()
        if not self.bank_id or self.bank_id.wizard_id != self:
            raise UserError(self.env._("Select a bank first."))
        return self.provider_id._enable_banking_start_authorization(self.bank_id.name)


class EnableBankingSelectBankLine(models.TransientModel):
    _name = "enable.banking.select.bank.line"
    _description = "Enable Banking institution"

    wizard_id = fields.Many2one(
        "enable.banking.select.bank", required=True, ondelete="cascade"
    )
    name = fields.Char(required=True)
