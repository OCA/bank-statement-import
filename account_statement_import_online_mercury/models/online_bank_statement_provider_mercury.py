# Copyright 2024 Ledo Enterprises
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
import json
import logging
from datetime import datetime, timedelta, timezone

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import formatLang

_logger = logging.getLogger(__name__)

MERCURY_API_BASE = "https://api.mercury.com/api/v1"
# Mercury allows up to 500 results per page
_PAGE_LIMIT = 500
_IMPORTED_STATUSES = ("pending", "sent")
# Statuses of a transaction that never moved money.
_RETRACTED_STATUSES = ("failed", "cancelled", "blocked")
# Statuses a pending line is settled on; any other is re-checked next pull.
_FINAL_STATUSES = ("sent", "reversed", *_RETRACTED_STATUSES)
# How long a line imported while pending keeps being re-checked.
_PENDING_RECHECK_DAYS = 90


class OnlineBankStatementProvider(models.Model):
    _inherit = "online.bank.statement.provider"

    mercury_account_id = fields.Char(
        string="Mercury Account ID",
        help="The Mercury account UUID shown in the Mercury dashboard URL "
        "(e.g. https://app.mercury.com/accounts/<uuid>). "
        "Leave blank to import from all accounts (first account used).",
    )
    mercury_include_pending = fields.Boolean(
        string="Include Pending Transactions",
        default=False,
        help="If enabled, transactions with status 'pending' are included. "
        "Each pull re-checks them: a line whose transaction then fails, is "
        "cancelled or blocked is removed, and one that posts for a different "
        "amount is corrected. A line that is reconciled, or that Odoo refuses "
        "to change, is flagged for review instead.",
    )

    @api.model
    def _get_available_services(self):
        return super()._get_available_services() + [
            ("mercury", "Mercury"),
        ]

    # ------------------------------------------------------------------
    # Core hook
    # ------------------------------------------------------------------

    def _obtain_statement_data(self, date_since, date_until):
        """Fetch Mercury transactions and return (lines, {}) for the base module."""
        self.ensure_one()
        if self.service != "mercury":
            return super()._obtain_statement_data(date_since, date_until)

        _logger.info(
            "Mercury: fetching transactions for journal %s from %s to %s",
            self.journal_id.name,
            date_since,
            date_until,
        )
        transactions = self._mercury_fetch_transactions(date_since, date_until)
        lines = [
            self._mercury_transaction_to_line(t)
            for t in transactions
            if t.get("status") in _IMPORTED_STATUSES
        ]
        _logger.info("Mercury: got %d transactions", len(lines))
        return lines, {}

    def _pull(self, date_since, date_until):
        """Pull, then settle the lines that were imported while pending."""
        debug_data = super()._pull(date_since, date_until)
        if self.env.context.get("account_statement_online_import_debug"):
            return debug_data
        for provider in self.filtered(lambda p: p.service == "mercury"):
            provider = provider.with_company(provider.company_id)
            try:
                provider._mercury_sync_pending_lines()
            except Exception:
                # Do not let one provider abort the scheduled pull of the others.
                if not self.env.context.get("scheduled"):
                    raise
                _logger.exception("Mercury: re-checking %s failed", provider.name)
        return debug_data

    # ------------------------------------------------------------------
    # Pending transactions
    # ------------------------------------------------------------------

    def _mercury_pending_lines(self):
        """Return (line, transaction id) for recent lines imported while pending."""
        self.ensure_one()
        cutoff = fields.Date.context_today(self) - timedelta(days=_PENDING_RECHECK_DAYS)
        lines = self.env["account.bank.statement.line"].search(
            [
                ("journal_id", "=", self.journal_id.id),
                ("date", ">=", cutoff),
                ("raw_data", "like", '"status": "pending"'),
            ]
        )
        pending = []
        for line in lines:
            try:
                transaction = json.loads(line.raw_data)
            except ValueError:
                continue
            if (
                isinstance(transaction, dict)
                and transaction.get("status") == "pending"
                and transaction.get("id")
            ):
                pending.append((line, transaction["id"]))
        return pending

    def _mercury_sync_pending_lines(self):
        """Apply what Mercury now reports for each line imported while pending."""
        self.ensure_one()
        pending = self._mercury_pending_lines()
        if not pending:
            return
        try:
            session = self._mercury_session()
            account_id = self._mercury_resolve_account_id(session)
        except UserError:
            # The pull itself failed on the same call and has reported it.
            return
        for line, transaction_id in pending:
            try:
                transaction = self._mercury_get(
                    session, f"/account/{account_id}/transaction/{transaction_id}"
                )
            except UserError:
                _logger.warning(
                    "Mercury: could not look up %s; retrying on the next pull",
                    transaction_id,
                    exc_info=True,
                )
                continue
            if transaction.get("status") in _FINAL_STATUSES:
                self._mercury_apply_status(line, transaction)

    def _mercury_apply_status(self, line, transaction):
        """Remove, correct or flag a pending line as its transaction settled."""
        status = transaction["status"]
        old = line.amount
        new = transaction.get("amount", old)
        if status == "sent" and line.currency_id.is_zero(new - old):
            line.raw_data = json.dumps(transaction)
            return
        statement = line.statement_id
        chain = self._mercury_statement_chain(statement)
        start = chain[:1].balance_start
        values = {
            "ref": line.payment_ref,
            "date": line.date,
            "old": formatLang(self.env, old, currency_obj=line.currency_id),
            "new": formatLang(self.env, new, currency_obj=line.currency_id),
            "status": status,
            "reason": transaction.get("reasonForFailure") or self.env._("no reason"),
        }
        if status == "reversed":
            blocker = self.env._("a reversal needs a decision by hand")
        elif line._seek_for_lines()[2]:
            blocker = self.env._("it is already reconciled, in whole or in part")
        elif statement and statement not in chain:
            blocker = self.env._("its statement balance was entered by hand")
        else:
            blocker = None
        if blocker:
            self._mercury_flag_line(line, transaction, values, blocker)
            return
        try:
            with self.env.cr.savepoint():
                if status == "sent":
                    line.write({"amount": new, "raw_data": json.dumps(transaction)})
                    message = self.env._(
                        "Corrected %(ref)s of %(date)s from %(old)s to %(new)s, "
                        "the amount Mercury posted.",
                        **values,
                    )
                else:
                    # Core refuses to delete a line from a valid statement;
                    # the chain below keeps that statement valid.
                    line.statement_id = False
                    line.unlink()
                    if statement and not statement.line_ids:
                        statement.unlink()
                    message = self.env._(
                        "Removed %(ref)s, %(old)s on %(date)s: Mercury reports "
                        "it %(status)s (%(reason)s).",
                        **values,
                    )
                self._mercury_rechain(chain, start)
        except UserError as error:
            self._mercury_flag_line(line, transaction, values, str(error))
            return
        _logger.info("Mercury: %s", message)
        self.message_post(body=message)

    def _mercury_flag_line(self, line, transaction, values, blocker):
        """Leave a line for review, once: it is no longer re-checked."""
        line.raw_data = json.dumps(transaction)
        message = self.env._(
            "Left %(ref)s, %(old)s on %(date)s unchanged although Mercury reports "
            "it %(status)s for %(new)s: %(blocker)s. Review it by hand.",
            blocker=blocker,
            **values,
        )
        _logger.warning("Mercury: %s", message)
        line.move_id.message_post(body=message)
        self.message_post(body=message)

    def _mercury_statement_chain(self, statement):
        """Return the statement and later ones whose balances only mirror lines."""
        chain = self.env["account.bank.statement"]
        if not statement:
            return chain
        later = self.env["account.bank.statement"].search(
            [
                ("journal_id", "=", self.journal_id.id),
                ("first_line_index", ">", statement.first_line_index),
            ],
            order="first_line_index",
        )
        currency = statement.currency_id
        start = statement.balance_start
        for candidate in statement | later:
            if currency.compare_amounts(
                candidate.balance_start, start
            ) or currency.compare_amounts(
                candidate.balance_end_real, candidate.balance_end
            ):
                break
            chain |= candidate
            start = candidate.balance_end_real
        return chain

    def _mercury_rechain(self, chain, start):
        """Re-chain declared balances over a statement chain from start."""
        for statement in chain.exists():
            statement.balance_start = start
            statement.balance_end_real = statement.balance_end
            start = statement.balance_end_real

    # ------------------------------------------------------------------
    # API helpers
    # ------------------------------------------------------------------

    def _mercury_session(self):
        """Return a requests.Session pre-configured with Mercury auth headers."""
        api_key = self.password
        if not api_key:
            raise UserError(
                _(
                    "Mercury API key is not configured. "
                    "Set it in the 'API Key / Password' field on the provider."
                )
            )
        # Mercury tokens must be sent as "secret-token:<token>" — normalize
        # whether the user pastes the full form or just the bare token.
        if not api_key.startswith("secret-token:"):
            api_key = f"secret-token:{api_key}"
        session = requests.Session()
        session.headers.update(
            {
                "Authorization": f"Bearer {api_key}",
                "Accept": "application/json",
            }
        )
        return session

    def _mercury_get(self, session, path, params=None):
        """GET from Mercury API; raise UserError on non-200."""
        url = f"{MERCURY_API_BASE}{path}"
        try:
            resp = session.get(url, params=params, timeout=30)
        except requests.RequestException as exc:
            raise UserError(
                _("Mercury API request failed: %(error)s") % {"error": str(exc)}
            ) from exc
        if resp.status_code == 401:
            raise UserError(_("Mercury API key is invalid or expired (HTTP 401)."))
        if not resp.ok:
            raise UserError(
                _("Mercury API returned HTTP %(status)s: %(body)s")
                % {"status": resp.status_code, "body": resp.text[:400]}
            )
        return resp.json()

    def _mercury_resolve_account_id(self, session):
        """Return the Mercury account UUID to use for this provider."""
        if self.mercury_account_id:
            return self.mercury_account_id
        # Auto-detect: pick first account
        data = self._mercury_get(session, "/accounts")
        accounts = data.get("accounts", [])
        if not accounts:
            raise UserError(_("No Mercury accounts found for this API key."))
        account_id = accounts[0]["id"]
        _logger.info(
            "Mercury: auto-selected account %s (%s)",
            accounts[0].get("name", ""),
            account_id,
        )
        return account_id

    def _mercury_fetch_transactions(self, date_since, date_until):
        """Return all transactions in [date_since, date_until] via cursor pagination."""
        session = self._mercury_session()
        account_id = self._mercury_resolve_account_id(session)

        def _fmt(dt):
            return dt.strftime("%Y-%m-%d") if hasattr(dt, "strftime") else str(dt)[:10]

        # Mercury date params are YYYY-MM-DD strings
        params = {
            "limit": _PAGE_LIMIT,
            "start": _fmt(date_since),
            "end": _fmt(date_until),
        }
        if not self.mercury_include_pending:
            params["status"] = "sent"

        path = f"/account/{account_id}/transactions"
        all_transactions = []

        while True:
            data = self._mercury_get(session, path, params=params)
            transactions = data.get("transactions", [])
            all_transactions.extend(transactions)

            # Cursor-based pagination — retain original filter params (date, status)
            next_cursor = data.get("page", {}).get("nextPage")
            if not next_cursor or len(transactions) < _PAGE_LIMIT:
                break
            params["offset"] = next_cursor

        return all_transactions

    # ------------------------------------------------------------------
    # Data mapping
    # ------------------------------------------------------------------

    def _mercury_transaction_to_line(self, transaction):
        """Map a Mercury transaction dict to an Odoo statement line dict."""
        amount = transaction.get("amount", 0.0)
        # Mercury uses positive for credits, negative for debits — matches Odoo sign
        # convention. Verify by checking bankDescription direction if needed.

        # Pick the best available date: postedAt > createdAt
        date_str = transaction.get("postedAt") or transaction.get("createdAt")
        date = self._mercury_parse_datetime(date_str)

        # Build reference from available description fields
        ref_parts = [
            transaction.get("bankDescription") or "",
            transaction.get("externalMemo") or "",
            transaction.get("note") or "",
        ]
        ref = " | ".join(p for p in ref_parts if p).strip() or "/"

        vals = {
            "date": date,
            "amount": amount,
            "ref": ref,
            "payment_ref": ref,
            "unique_import_id": transaction["id"],
            "raw_data": json.dumps(transaction),
        }

        counterparty_name = transaction.get("counterpartyName") or transaction.get(
            "counterpartyNickname"
        )
        if counterparty_name:
            vals["partner_name"] = counterparty_name

        account_number = transaction.get("counterpartyAccountNumber")
        if account_number:
            vals["account_number"] = account_number

        return vals

    @staticmethod
    def _mercury_parse_datetime(dt_str):
        """Parse Mercury ISO-8601 UTC timestamp to a naive local datetime."""
        if not dt_str:
            return datetime.now()
        # Handle both 'Z' suffix and '+00:00'
        dt_str = dt_str.replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(dt_str)
        except ValueError:
            _logger.debug("Mercury: could not parse date %r, using now()", dt_str)
            return datetime.now()
        # Convert to UTC-naive for Odoo
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
