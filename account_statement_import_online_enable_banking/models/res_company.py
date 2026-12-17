# Copyright 2026 Bernat Obrador(APSL-Nagarro)<bernat.obrador@nagarro.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import email_normalize


class ResCompany(models.Model):
    _inherit = "res.company"

    eb_callback_url = fields.Char(
        string="Redirect URL", compute="_compute_eb_callback_url"
    )

    eb_public_email = fields.Char(
        string="Data protection contact", copy=False, groups="base.group_system"
    )
    eb_privacy = fields.Text(
        string="Privacy notice", copy=False, groups="base.group_system"
    )
    eb_terms = fields.Text(
        string="Terms of use", copy=False, groups="base.group_system"
    )
    eb_publish = fields.Boolean(
        string="Publish both documents", copy=False, groups="base.group_system"
    )
    eb_privacy_url = fields.Char(string="Privacy URL", compute="_compute_eb_urls")
    eb_terms_url = fields.Char(string="Terms URL", compute="_compute_eb_urls")

    def _compute_eb_callback_url(self):
        for company in self:
            company.eb_callback_url = (
                company.get_base_url().rstrip("/") + "/enable_banking/response"
            )

    def _compute_eb_urls(self):
        for company in self:
            base = company.get_base_url().rstrip("/") + "/enable_banking"
            company.eb_privacy_url = f"{base}/privacy/{company.id}"
            company.eb_terms_url = f"{base}/terms/{company.id}"

    @api.constrains("eb_publish", "eb_privacy", "eb_terms", "eb_public_email")
    def _check_eb_documents(self):
        for company in self.filtered("eb_publish"):
            if any(
                marker in (company.eb_privacy or "") + (company.eb_terms or "")
                for marker in ("[Complete", "[Completar")
            ):
                raise ValidationError(
                    self.env._("Complete the draft sections before publishing.")
                )
            if not (
                email_normalize(company.eb_public_email or "")
                and (company.eb_privacy or "").strip()
                and (company.eb_terms or "").strip()
            ):
                raise ValidationError(
                    self.env._(
                        "Enter a contact email and both documents before publishing."
                    )
                )

    def action_eb_draft(self):
        """Fill only empty fields and require review before publication."""
        self.ensure_one()
        if not self.env.user.has_group("base.group_system"):
            raise AccessError(
                self.env._("Only an administrator can prepare these documents.")
            )
        privacy = self.env._(
            "%(company)s uses Enable Banking to import authorized bank transactions "
            "into Odoo "
            "for accounting and reconciliation. Data may include IBANs, dates, "
            "amounts, "
            "descriptions and counterparty information.\n\n"
            "Banks provide the information through Enable Banking. Imported "
            "transactions "
            "are stored in the Odoo database.\n\n"
            "[Complete the legal basis, hosting, recipients, transfers, retention and"
            " rights.]\n\n"
            "For privacy inquiries, please use the contact information displayed "
            "below.",
            company=self.name,
        )
        terms = self.env._(
            "This integration is intended for internal use by %(company)s. Only "
            "authorized "
            "users may connect bank accounts.\n\n"
            "The connector retrieves bank transactions for reconciliation in Odoo. "
            "Access is read-only and authorization may require renewal.\n\n"
            "Use the disconnect option or revoke consent through Enable Banking to "
            "stop "
            "further access. Previously imported records follow the retention "
            "policy.\n\n"
            "[Complete the internal terms of use and support contact details.]",
            company=self.name,
        )
        self.write(
            {
                "eb_privacy": self.eb_privacy or privacy,
                "eb_terms": self.eb_terms or terms,
            }
        )
        return {"type": "ir.actions.client", "tag": "reload"}
