# Copyright 2026 Bernat Obrador(APSL-Nagarro)<bernat.obrador@nagarro.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import time

import jwt
import requests

from odoo import fields, models
from odoo.exceptions import AccessError, UserError

API_URL = "https://api.enablebanking.com"


class EnableBankingApplication(models.Model):
    _name = "enable.banking.application"
    _description = "Enable Banking Application"
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one(
        comodel_name="res.company",
        required=True,
        default=lambda self: self.env.company,
        ondelete="restrict",
    )
    application_id = fields.Char(required=True, copy=False)
    private_key = fields.Text(
        required=True,
        copy=False,
        groups="account.group_account_manager,base.group_system",
    )
    redirect_url = fields.Char(related="company_id.eb_callback_url")
    session_ids = fields.One2many(
        comodel_name="enable.banking.session", inverse_name="application_id"
    )
    _company_app_unique = models.Constraint(
        "UNIQUE(company_id, application_id)",
        "This application is already configured for this company.",
    )

    def write(self, vals):
        if {"company_id", "application_id"} & vals.keys():
            for app in self:
                if app.sudo().session_ids and (
                    vals.get("company_id", app.company_id.id) != app.company_id.id
                    or vals.get("application_id", app.application_id)
                    != app.application_id
                ):
                    raise UserError(
                        self.env._(
                            "Create a new application instead of changing an "
                            "application with sessions."
                        )
                    )
        return super().write(vals)

    def _token(self):
        self.ensure_one()
        now = int(time.time())
        try:
            return jwt.encode(
                {
                    "iss": "enablebanking.com",
                    "aud": "api.enablebanking.com",
                    "iat": now,
                    "exp": now + 300,
                },
                self.sudo().private_key.strip(),
                algorithm="RS256",
                headers={"kid": self.application_id},
            )
        except (
            ValueError,
            TypeError,
            AttributeError,
            getattr(jwt, "PyJWTError", ValueError),
        ) as exc:
            raise UserError(
                self.env._(
                    "Invalid Enable Banking RSA private key. Install PyJWT, not jwt."
                )
            ) from exc

    def _request(self, endpoint, method="GET", allow_not_found=False, **kwargs):
        self.ensure_one()
        api_url = (
            self.env["ir.config_parameter"].sudo().get_param("enable_banking.api_url")
            or API_URL
        )
        try:
            response = requests.request(
                method,
                api_url + endpoint,
                headers={
                    "Authorization": f"Bearer {self._token()}",
                    "Accept": "application/json",
                },
                timeout=60,
                allow_redirects=False,
                **kwargs,
            )
        except requests.RequestException as exc:
            raise UserError(self.env._("Could not connect to Enable Banking.")) from exc
        if allow_not_found and method == "DELETE" and response.status_code == 404:
            return {}
        if not 200 <= response.status_code < 300:
            messages = {
                401: self.env._(
                    "Enable Banking rejected the credentials or authorization."
                ),
                403: self.env._(
                    "Enable Banking denied access. Check the linked accounts and "
                    "permissions."
                ),
                429: self.env._("Enable Banking rate limit reached. Try again later."),
            }
            raise UserError(
                messages.get(response.status_code)
                or self.env._("Enable Banking returned HTTP %s.", response.status_code)
            )
        if response.status_code == 204:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise UserError(self.env._("Invalid Enable Banking response.")) from exc


class EnableBankingSession(models.Model):
    _name = "enable.banking.session"
    _description = "Enable Banking Session"
    _check_company_auto = True
    _order = "expiration desc, id desc"
    _rec_name = "bank"

    application_id = fields.Many2one(
        "enable.banking.application",
        required=True,
        ondelete="restrict",
        check_company=True,
    )
    company_id = fields.Many2one(related="application_id.company_id", store=True)
    remote_id = fields.Char(
        required=True,
        copy=False,
        groups="account.group_account_manager,base.group_system",
    )
    bank = fields.Char(required=True)
    country_id = fields.Many2one("res.country", required=True)
    psu_type = fields.Selection(
        [("business", "Business"), ("personal", "Personal")], required=True
    )
    expiration = fields.Datetime(required=True)
    revoked = fields.Boolean(default=False, copy=False)
    accounts = fields.Json(
        copy=False, groups="account.group_account_manager,base.group_system"
    )
    provider_ids = fields.One2many(
        "online.bank.statement.provider", "enable_banking_session_ref"
    )
    _remote_unique = models.Constraint(
        "UNIQUE(application_id, remote_id)", "This session is already registered."
    )

    def _account_uid(self, iban):
        self.ensure_one()
        matches = [
            account["uid"]
            for account in self.sudo().accounts or []
            if account.get("iban") == iban and account.get("uid")
        ]
        return matches[0] if len(matches) == 1 else False

    def _revoke(self):
        self.ensure_one()
        if not self.revoked and self.expiration > fields.Datetime.now():
            self.application_id._request(
                f"/sessions/{self.sudo().remote_id}",
                method="DELETE",
                allow_not_found=True,
            )
        self.sudo().revoked = True

    def action_revoke(self):
        self.ensure_one()
        self.check_access("read")
        if not (
            self.env.user.has_group("account.group_account_manager")
            or self.env.user.has_group("base.group_system")
        ):
            raise AccessError(
                self.env._("Only an accounting manager can revoke a shared session.")
            )
        self.env.cr.execute(
            "SELECT id FROM enable_banking_session WHERE id = %s FOR UPDATE", [self.id]
        )
        self.invalidate_recordset()
        self._revoke()
        for provider in self.sudo().provider_ids:
            provider.message_post(
                body=self.env._("The shared Enable Banking session has been revoked.")
            )
        return {"type": "ir.actions.client", "tag": "reload"}
