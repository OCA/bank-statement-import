# Copyright 2026 Bernat Obrador(APSL-Nagarro)<bernat.obrador@nagarro.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)


class OnlineBankStatementProvider(models.Model):
    _inherit = "online.bank.statement.provider"

    enable_banking_app_id = fields.Many2one(
        comodel_name="enable.banking.application", copy=False, ondelete="restrict"
    )
    enable_banking_session_ref = fields.Many2one(
        comodel_name="enable.banking.session",
        copy=False,
        readonly=True,
        ondelete="restrict",
    )
    enable_banking_state_user_id = fields.Many2one(
        comodel_name="res.users", copy=False, groups="base.group_system"
    )
    enable_banking_state_app_id = fields.Many2one(
        comodel_name="enable.banking.application",
        copy=False,
        groups="base.group_system",
    )
    enable_banking_expiry_notified = fields.Boolean(copy=False, readonly=True)

    enable_banking_country_id = fields.Many2one(
        comodel_name="res.country",
        compute="_compute_enable_banking_country_id",
        store=True,
        readonly=False,
    )
    enable_banking_psu_type = fields.Selection(
        [("business", "Business"), ("personal", "Personal")], default="business"
    )
    enable_banking_bank = fields.Char(readonly=True, copy=False)
    enable_banking_session_id = fields.Char(readonly=True, copy=False)
    enable_banking_account_id = fields.Char(readonly=True, copy=False)
    enable_banking_iban = fields.Char(readonly=True, copy=False)
    enable_banking_expiration = fields.Datetime(readonly=True, copy=False)
    enable_banking_state = fields.Char(copy=False, groups="base.group_system")
    enable_banking_state_expiration = fields.Datetime(
        copy=False, groups="base.group_system"
    )

    _ENABLE_BANKING_CONNECTION_FIELDS = frozenset(
        {
            "enable_banking_session_ref",
            "enable_banking_session_id",
            "enable_banking_account_id",
            "enable_banking_iban",
            "enable_banking_bank",
            "enable_banking_expiration",
            "enable_banking_state",
            "enable_banking_state_expiration",
            "enable_banking_state_user_id",
            "enable_banking_state_app_id",
            "enable_banking_expiry_notified",
        }
    )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(
            self._ENABLE_BANKING_CONNECTION_FIELDS & vals.keys() for vals in vals_list
        ):
            raise AccessError(
                self.env._(
                    "Bank authorizations must be managed through the connection "
                    "actions."
                )
            )
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and self._ENABLE_BANKING_CONNECTION_FIELDS & vals.keys():
            raise AccessError(
                self.env._(
                    "Bank authorizations must be managed through the connection "
                    "actions."
                )
            )
        result = super().write(vals)
        if {
            "enable_banking_app_id",
            "enable_banking_country_id",
            "enable_banking_psu_type",
            "journal_id",
        } & vals.keys():
            self.sudo().filtered("enable_banking_state").write(
                {
                    "enable_banking_state": False,
                    "enable_banking_state_expiration": False,
                    "enable_banking_state_user_id": False,
                    "enable_banking_state_app_id": False,
                }
            )
        return result

    @api.depends("journal_id.company_id.country_id")
    def _compute_enable_banking_country_id(self):
        for provider in self:
            provider.enable_banking_country_id = provider.company_id.country_id

    @api.model
    def _get_available_services(self):
        return super()._get_available_services() + [
            ("enable_banking", "Enable Banking")
        ]

    def _enable_banking_request(self, endpoint, method="GET", **kwargs):
        self.ensure_one()
        app = self.enable_banking_app_id
        if not app or app.company_id != self.company_id:
            raise UserError(
                self.env._("Configure an Enable Banking application for this company.")
            )
        return app._request(endpoint, method=method, **kwargs)

    def _enable_banking_check_configuration(self):
        self.ensure_one()
        self.check_access("write")
        if (
            self.service != "enable_banking"
            or not self.account_number
            or not self.enable_banking_country_id
            or not self.enable_banking_psu_type
            or not self.enable_banking_app_id
            or self.enable_banking_app_id.company_id != self.company_id
        ):
            raise UserError(
                self.env._(
                    "Configure the application, bank account, country and customer "
                    "type first."
                )
            )

    def _enable_banking_get_banks(self):
        self.ensure_one()
        return [
            bank
            for bank in self._enable_banking_request("/aspsps").get("aspsps", [])
            if bank["country"] == self.enable_banking_country_id.code
            and self.enable_banking_psu_type in bank.get("psu_types", [])
        ]

    def action_enable_banking_select_bank(self):
        self._enable_banking_check_configuration()
        wizard = self.env["enable.banking.select.bank"].create(
            {
                "provider_id": self.id,
                "line_ids": [
                    fields.Command.create({"name": bank["name"]})
                    for bank in self._enable_banking_get_banks()
                ],
            }
        )
        return {
            "type": "ir.actions.act_window",
            "res_model": wizard._name,
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
            "name": self.env._("Select bank"),
        }

    def _enable_banking_start_authorization(self, bank_name):
        self._enable_banking_check_configuration()
        bank = next(
            (
                bank
                for bank in self._enable_banking_get_banks()
                if bank["name"] == bank_name
            ),
            None,
        )
        if not bank:
            raise UserError(self.env._("The selected bank is not available."))
        state = uuid4().hex
        valid_until = datetime.now(timezone.utc) + timedelta(
            seconds=bank["maximum_consent_validity"]
        )
        data = self._enable_banking_request(
            "/auth",
            method="POST",
            json={
                "access": {
                    "valid_until": valid_until.isoformat(),
                    "transactions": True,
                },
                "aspsp": {"name": bank_name, "country": bank["country"]},
                "state": state,
                "redirect_url": self.enable_banking_app_id.redirect_url,
                "psu_type": self.enable_banking_psu_type,
            },
        )
        self.sudo().write(
            {
                "enable_banking_state": state,
                "enable_banking_state_user_id": self.env.uid,
                "enable_banking_state_app_id": self.enable_banking_app_id.id,
                "enable_banking_state_expiration": fields.Datetime.now()
                + timedelta(minutes=30),
            }
        )
        return {"type": "ir.actions.act_url", "url": data["url"], "target": "self"}

    def _enable_banking_finish_authorization(self, code):
        self._enable_banking_check_configuration()
        data = self._enable_banking_request(
            "/sessions", method="POST", json={"code": code}
        )
        iban = self.account_number.upper()
        accounts = [
            {
                "uid": account["uid"],
                "iban": ((account.get("account_id") or {}).get("iban") or "")
                .replace(" ", "")
                .upper(),
            }
            for account in data["accounts"]
            if account.get("uid")
        ]
        if len([account for account in accounts if account["iban"] == iban]) != 1:
            # No journal can use this newly created authorization.
            self._enable_banking_request(
                f"/sessions/{data['session_id']}", method="DELETE"
            )
            raise UserError(
                self.env._(
                    "The authorized accounts do not contain a unique match for the "
                    "journal IBAN."
                )
            )
        expiration = (
            datetime.fromisoformat(data["access"]["valid_until"].replace("Z", "+00:00"))
            .astimezone(timezone.utc)
            .replace(tzinfo=None)
        )
        session = (
            self.env["enable.banking.session"]
            .sudo()
            .create(
                {
                    "application_id": self.enable_banking_app_id.id,
                    "remote_id": data["session_id"],
                    "bank": data["aspsp"]["name"],
                    "country_id": self.enable_banking_country_id.id,
                    "psu_type": self.enable_banking_psu_type,
                    "expiration": expiration,
                    "accounts": accounts,
                }
            )
        )
        old_session = self.enable_banking_session_ref
        self._enable_banking_attach(session)
        self._enable_banking_cleanup_session(old_session, session)
        self.message_post(
            body=self.env._("Enable Banking account successfully connected.")
        )

    def _enable_banking_cleanup_session(self, old_session, new_session):
        if not old_session or old_session == new_session:
            return
        self.env.cr.execute(
            "SELECT id FROM enable_banking_session WHERE id = %s FOR UPDATE",
            [old_session.id],
        )
        old_session.invalidate_recordset()
        if old_session.sudo().with_context(active_test=False).provider_ids:
            return
        try:
            old_session._revoke()
        except UserError:
            self.message_post(
                body=self.env._(
                    "The new authorization is active. Revoke the previous session "
                    "from the Enable Banking control panel."
                )
            )

    def _enable_banking_attach(self, session):
        self.ensure_one()
        self._enable_banking_check_configuration()
        session = session.sudo()
        self.env.cr.execute(
            "SELECT id FROM enable_banking_session WHERE id = %s FOR UPDATE",
            [session.id],
        )
        session.invalidate_recordset()
        uid = session._account_uid(self.account_number.upper())
        if (
            not uid
            or session.revoked
            or session.expiration <= fields.Datetime.now()
            or session.application_id != self.enable_banking_app_id
            or session.country_id != self.enable_banking_country_id
            or session.psu_type != self.enable_banking_psu_type
        ):
            raise UserError(
                self.env._("No valid authorization matches this bank account.")
            )
        self.sudo().write(
            {
                "enable_banking_session_ref": session.id,
                "enable_banking_session_id": session.remote_id,
                "enable_banking_account_id": uid,
                "enable_banking_iban": self.account_number.upper(),
                "enable_banking_bank": session.bank,
                "enable_banking_expiration": session.expiration,
                "enable_banking_expiry_notified": False,
            }
        )

    def action_enable_banking_reuse_session(self):
        self._enable_banking_check_configuration()
        sessions = self.env["enable.banking.session"].search(
            [
                ("application_id", "=", self.enable_banking_app_id.id),
                ("country_id", "=", self.enable_banking_country_id.id),
                ("psu_type", "=", self.enable_banking_psu_type),
                ("revoked", "=", False),
                ("expiration", ">", fields.Datetime.now()),
            ]
        )
        for session in sessions:
            if session._account_uid(self.account_number.upper()):
                old_session = self.enable_banking_session_ref
                self._enable_banking_attach(session)
                self._enable_banking_cleanup_session(old_session, session)
                return {"type": "ir.actions.client", "tag": "reload"}
        raise UserError(
            self.env._("No matching session found. Connect to the bank first.")
        )

    def action_enable_banking_disconnect(self):
        self.ensure_one()
        self.check_access("write")
        session = self.enable_banking_session_ref
        if session:
            self.env.cr.execute(
                "SELECT id FROM enable_banking_session WHERE id = %s FOR UPDATE",
                [session.id],
            )
            session.invalidate_recordset()
            others = (
                session.sudo().with_context(active_test=False).provider_ids
                - self.sudo()
            )
            if not others:
                session._revoke()
        self.sudo().write(
            {
                "enable_banking_session_ref": False,
                "enable_banking_session_id": False,
                "enable_banking_account_id": False,
                "enable_banking_iban": False,
                "enable_banking_expiration": False,
                "enable_banking_state": False,
                "enable_banking_state_expiration": False,
                "enable_banking_state_user_id": False,
                "enable_banking_state_app_id": False,
                "enable_banking_bank": False,
                "enable_banking_expiry_notified": False,
            }
        )

    @api.model
    def _enable_banking_notify_expiring(self):
        for provider in self.search(
            [
                ("service", "=", "enable_banking"),
                ("enable_banking_session_ref", "!=", False),
                ("enable_banking_expiry_notified", "=", False),
                (
                    "enable_banking_expiration",
                    "<=",
                    fields.Datetime.now() + timedelta(days=7),
                ),
            ]
        ):
            provider.message_post(
                body=self.env._(
                    "Enable Banking authorization expires on %s. Renew it to continue"
                    " synchronization.",
                    provider.enable_banking_expiration,
                )
            )
            provider.sudo().enable_banking_expiry_notified = True

    def _obtain_statement_data(self, date_since, date_until):
        self.ensure_one()
        if self.service != "enable_banking":
            return super()._obtain_statement_data(date_since, date_until)
        if (
            not self.account_number
            or not self.enable_banking_session_ref
            or self.enable_banking_session_ref.expiration <= fields.Datetime.now()
            or self.enable_banking_session_ref.revoked
            or self.enable_banking_session_ref.application_id
            != self.enable_banking_app_id
            or self.enable_banking_session_ref.country_id
            != self.enable_banking_country_id
            or self.enable_banking_session_ref.psu_type != self.enable_banking_psu_type
            or self.enable_banking_session_ref._account_uid(self.account_number.upper())
            != self.enable_banking_account_id
            or not self.enable_banking_account_id
            or not self.enable_banking_expiration
            or self.enable_banking_expiration <= fields.Datetime.now()
            or self.enable_banking_iban != (self.account_number or "").upper()
        ):
            raise UserError(
                self.env._(
                    "Connect or renew the Enable Banking authorization "
                    "before importing transactions."
                )
            )
        start = self._utc_to_provider_tz(date_since).date()
        end = self._utc_to_provider_tz(date_until - timedelta(microseconds=1)).date()
        end = min(end, self._utc_to_provider_tz(fields.Datetime.now()).date())
        if start > end:
            return [], {}
        lines = []
        seen = set()
        for transaction in self._enable_banking_transactions(start, end):
            if transaction.get("status") != "BOOK":
                continue
            line = self._enable_banking_prepare_line(transaction)
            if (
                start <= self._utc_to_provider_tz(line["date"]).date() <= end
                and line["unique_import_id"] not in seen
            ):
                seen.add(line["unique_import_id"])
                lines.append(line)
        lines.sort(key=lambda line: line["date"])
        for sequence, line in enumerate(lines, 1):
            line["sequence"] = sequence
        _logger.debug(
            "Enable Banking journal %s: %s booked transactions for %s - %s",
            self.journal_id.id,
            len(lines),
            start,
            end,
        )
        return lines, {}

    def _enable_banking_transactions(self, start, end):
        params = {
            "date_from": start.isoformat(),
            "date_to": end.isoformat(),
            "transaction_status": "BOOK",
        }
        seen = set()
        while True:
            data = self._enable_banking_request(
                f"/accounts/{self.enable_banking_account_id}/transactions",
                params=params.copy(),
            )
            yield from data["transactions"]
            key = data.get("continuation_key")
            if not key:
                break
            if key in seen:
                raise UserError(
                    self.env._("Enable Banking returned a repeated pagination key.")
                )
            seen.add(key)
            params["continuation_key"] = key

    def _enable_banking_prepare_line(self, transaction):
        reference = transaction.get("entry_reference")
        if not reference:
            raise UserError(
                self.env._(
                    "A booked transaction has no stable entry reference. "
                    "Import stopped to avoid duplicates."
                )
            )
        date = (
            transaction.get("booking_date")
            or transaction.get("value_date")
            or transaction.get("transaction_date")
        )
        if not date:
            raise UserError(self.env._("A booked transaction has no date."))
        amount_data = transaction["transaction_amount"]
        currency = self.journal_id.currency_id or self.company_id.currency_id
        if amount_data["currency"] != currency.name:
            raise UserError(
                self.env._("Transaction currency differs from the journal currency.")
            )
        indicator = transaction["credit_debit_indicator"]
        if indicator not in ("CRDT", "DBIT"):
            raise UserError(self.env._("Unknown credit/debit indicator."))
        amount = abs(Decimal(amount_data["amount"])) * (
            1 if indicator == "CRDT" else -1
        )
        party = "debtor" if indicator == "CRDT" else "creditor"
        name = (transaction.get(party) or {}).get("name")
        iban = (transaction.get(party + "_account") or {}).get("iban")
        return {
            "date": self._provider_tz_to_utc(fields.Datetime.to_datetime(date)),
            "amount": float(amount),
            "unique_import_id": "enable_banking-" + reference,
            "partner_name": name or False,
            "account_number": iban
            if iban and iban.replace(" ", "").upper() != self.account_number.upper()
            else False,
            "ref": name or "/",
            "payment_ref": " ".join(transaction.get("remittance_information") or [])
            or transaction.get("reference_number")
            or name
            or "/",
            "transaction_type": (transaction.get("bank_transaction_code") or {}).get(
                "code", ""
            ),
            "narration": transaction.get("note") or "",
        }

    def _pull(self, date_since, date_until):
        providers = self.filtered(lambda provider: provider.service == "enable_banking")
        debug_data = super(OnlineBankStatementProvider, self - providers)._pull(
            date_since, date_until
        )

        for provider in providers:
            debug_data += provider.with_company(
                provider.company_id
            )._enable_banking_pull(date_since, date_until)

        return debug_data

    def _enable_banking_pull(self, date_since, date_until):
        self.ensure_one()
        scheduled = self.env.context.get("scheduled")
        debug = self.env.context.get("account_statement_online_import_debug")

        period_since = self._get_statement_date_since(
            self._utc_to_provider_tz(date_since)
        )
        period_until = (
            self._get_statement_date_since(
                self._utc_to_provider_tz(date_until - timedelta(microseconds=1))
            )
            + self._get_statement_date_step()
        )

        start = self._provider_tz_to_utc(period_since)
        end = self._provider_tz_to_utc(period_until)

        if start >= end:
            if scheduled:
                self._schedule_next_run()
            return []

        try:
            lines, _ = self._obtain_statement_data(start, end)
        except Exception as exc:
            if not scheduled:
                raise

            self._log_provider_exception(exc, start, end)
            self._schedule_next_run(failed_since=start)
            return []

        grouped_lines = {}

        for line in lines:
            period = self._get_statement_date_since(
                self._utc_to_provider_tz(line["date"])
            )
            grouped_lines.setdefault(period, []).append(line)

        debug_data = []

        for period, statement_lines in sorted(grouped_lines.items()):
            statement_since = self._provider_tz_to_utc(period)
            statement_until = self._provider_tz_to_utc(
                period + self._get_statement_date_step()
            )

            for sequence, line in enumerate(statement_lines, 1):
                line["sequence"] = sequence

            if debug:
                debug_data.extend([statement_lines, {}])
            else:
                self._create_or_update_statement(
                    (statement_lines, {}),
                    statement_since,
                    statement_until,
                )

        if scheduled:
            self._schedule_next_run()

        return debug_data
