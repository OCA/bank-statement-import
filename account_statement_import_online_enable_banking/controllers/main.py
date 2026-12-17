# Copyright 2026 Bernat Obrador(APSL-Nagarro)<bernat.obrador@nagarro.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from werkzeug.utils import redirect

from odoo import fields, http
from odoo.exceptions import UserError
from odoo.http import request


class EnableBankingController(http.Controller):
    @http.route("/enable_banking/response", type="http", auth="user", methods=["GET"])
    def enable_banking_response(self, state=None, code=None, error=None, **kwargs):
        if not state:
            raise request.not_found()
        provider = (
            request.env["online.bank.statement.provider"]
            .sudo()
            .search(
                [
                    ("service", "=", "enable_banking"),
                    ("enable_banking_state", "=", state),
                    ("enable_banking_state_expiration", ">", fields.Datetime.now()),
                ],
                limit=1,
            )
        )
        if not provider:
            raise request.not_found()
        provider.with_user(request.env.user).check_access("write")
        # Serialize callbacks and consume the state only once.
        request.env.cr.execute(
            "SELECT id FROM online_bank_statement_provider WHERE id = %s FOR UPDATE",
            [provider.id],
        )
        provider.invalidate_recordset()
        if (
            provider.enable_banking_state != state
            or provider.enable_banking_state_expiration <= fields.Datetime.now()
            or provider.enable_banking_state_user_id != request.env.user
            or provider.enable_banking_state_app_id != provider.enable_banking_app_id
        ):
            raise request.not_found()
        provider.write(
            {
                "enable_banking_state": False,
                "enable_banking_state_expiration": False,
                "enable_banking_state_user_id": False,
                "enable_banking_state_app_id": False,
            }
        )
        if error or not code:
            provider.message_post(
                body=request.env._(
                    "Enable Banking authorization was cancelled or failed."
                )
            )
        else:
            try:
                with request.env.cr.savepoint():
                    provider.with_user(
                        request.env.user
                    )._enable_banking_finish_authorization(code)
            except UserError as exc:
                provider.message_post(body=str(exc))
        return redirect(f"/odoo/online.bank.statement.provider/{provider.id}", code=303)
