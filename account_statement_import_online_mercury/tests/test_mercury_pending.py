# Copyright 2026 Ledo Enterprises
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
from datetime import datetime, time, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger

ACCOUNT = "acct-uuid-001"
PROVIDER_LOG = (
    "odoo.addons.account_statement_import_online_mercury.models"
    ".online_bank_statement_provider_mercury"
)


class TestMercuryPending(TransactionCase):
    """Lines imported while pending follow what Mercury does with them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.tz = "UTC"
        cls.today = fields.Date.context_today(cls.env.user)
        Account = cls.env["account.account"]
        cls.suspense = Account.create(
            {"name": "Suspense", "code": "1014021", "account_type": "asset_current"}
        )
        cls.revenue = Account.create(
            {"name": "Revenue", "code": "4000021", "account_type": "income"}
        )
        cls.provider = cls._make_provider("MRCPND")
        cls.journal = cls.provider.journal_id

    @classmethod
    def _make_provider(cls, code, **values):
        journal = cls.env["account.journal"].create(
            {
                "name": f"Mercury {code}",
                "type": "bank",
                "code": code,
                "bank_statements_source": "online",
                "suspense_account_id": cls.suspense.id,
            }
        )
        return cls.env["online.bank.statement.provider"].create(
            {
                "journal_id": journal.id,
                "service": "mercury",
                "password": "test-api-key",
                "mercury_account_id": ACCOUNT,
                "mercury_include_pending": True,
                "statement_creation_mode": "daily",
                "tz": "UTC",
                **values,
            }
        )

    def setUp(self):
        super().setUp()
        self.mercury = {}  # transaction id -> transaction, as Mercury holds it
        self.lookups = []  # transaction ids fetched one by one
        self.broken = set()  # transaction ids whose lookup fails

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _txn(self, txn_id, amount, status, days_ago):
        stamp = datetime.combine(
            self.today - timedelta(days=days_ago), time(12, 0)
        ).isoformat()
        self.mercury[txn_id] = {
            "id": txn_id,
            "amount": amount,
            "status": status,
            "bankDescription": f"TXN {txn_id}",
            "createdAt": f"{stamp}Z",
            "postedAt": f"{stamp}Z" if status == "sent" else None,
            "reasonForFailure": None,
        }

    def _set(self, txn_id, **changes):
        self.mercury[txn_id] = dict(self.mercury[txn_id], **changes)

    def _api(self, session, path, params=None):
        if path.endswith("/transactions"):
            return {"transactions": list(self.mercury.values()), "page": {}}
        prefix = f"/account/{ACCOUNT}/transaction/"
        if path.startswith(prefix):
            txn_id = path[len(prefix) :]
            self.lookups.append(txn_id)
            if txn_id in self.broken:
                raise UserError(self.env._("Mercury API returned HTTP 404"))
            return self.mercury[txn_id]
        raise AssertionError(f"unexpected call {path}")

    def _pull(self, provider=None):
        provider = provider or self.provider
        since = datetime.combine(self.today - timedelta(days=15), time.min)
        until = datetime.combine(self.today + timedelta(days=1), time.min)
        with patch.object(type(provider), "_mercury_get", side_effect=self._api):
            provider._pull(since, until)

    def _line(self, txn_id, journal=None):
        return self.env["account.bank.statement.line"].search(
            [
                ("journal_id", "=", (journal or self.journal).id),
                ("unique_import_id", "=like", f"%{txn_id}"),
            ]
        )

    def _statements(self):
        return self.env["account.bank.statement"].search(
            [("journal_id", "=", self.journal.id)], order="first_line_index"
        )

    def _balances(self):
        return [
            (s.balance_start, s.balance_end, s.balance_end_real)
            for s in self._statements()
        ]

    def _assert_valid(self):
        self.assertTrue(all(self._statements().mapped("is_valid")))

    def _status(self, line):
        return json.loads(line.raw_data)["status"]

    def _suspense_line(self, line):
        return line.move_id.line_ids.filtered(lambda ml: ml.account_id == self.suspense)

    def _reconcile(self, line):
        self._suspense_line(line).account_id = self.revenue
        self.assertTrue(line.is_reconciled)

    def _messages(self, record):
        return " ".join(record.message_ids.mapped("body"))

    # ------------------------------------------------------------------
    # Import
    # ------------------------------------------------------------------

    def test_only_pending_and_sent_are_imported(self):
        dead = ("failed", "cancelled", "blocked", "reversed")
        for status in dead:
            self._txn(status, 10.0, status, 10)
        self._txn("check", 100.0, "pending", 10)
        self._pull()
        self.assertTrue(self._line("check"))
        for status in dead:
            self.assertFalse(self._line(status), status)

    # ------------------------------------------------------------------
    # Pending line that never moved money
    # ------------------------------------------------------------------

    def test_failed_line_is_removed_with_its_statement(self):
        self._txn("check", 100.0, "pending", 10)
        self._txn("wire", 50.0, "sent", 5)
        self._pull()
        self.assertEqual(self._balances(), [(0, 100, 100), (100, 150, 150)])

        self._set("check", status="failed", reasonForFailure="Returned")
        self._pull()

        self.assertFalse(self._line("check"))
        self.assertEqual(self._balances(), [(0, 50, 50)])
        self._assert_valid()
        self.assertIn("Removed", self._messages(self.provider))
        self.assertIn("Returned", self._messages(self.provider))

        # Still in Mercury's list as failed: must not come back.
        self._pull()
        self.assertFalse(self._line("check"))

    def test_cancelled_line_sharing_a_statement(self):
        self._txn("check", 100.0, "pending", 10)
        self._txn("fee", 30.0, "sent", 10)
        self._txn("wire", 50.0, "sent", 5)
        self._pull()
        self.assertEqual(self._balances(), [(0, 130, 130), (130, 180, 180)])

        self._set("check", status="cancelled")
        self._pull()

        self.assertFalse(self._line("check"))
        self.assertEqual(self._balances(), [(0, 30, 30), (30, 80, 80)])
        self._assert_valid()

    def test_blocked_line_is_removed(self):
        self._txn("card", -20.0, "pending", 10)
        self._pull()
        self._set("card", status="blocked")
        self._pull()
        self.assertFalse(self._line("card"))

    def test_line_without_statement_is_removed(self):
        provider = self._make_provider("MRCNST", create_statement=False)
        self._txn("check", 100.0, "pending", 10)
        self._pull(provider)
        line = self._line("check", provider.journal_id)
        self.assertTrue(line)
        self.assertFalse(line.statement_id)

        self._set("check", status="failed")
        self._pull(provider)
        self.assertFalse(line.exists())

    def test_audit_trail_cancels_the_entry(self):
        company = self.env.company
        trail = "restrictive_audit_trail"  # check_account_audit_trail before 19.0
        if trail not in company._fields:
            trail = "check_account_audit_trail"
        company[trail] = True
        self._txn("check", 100.0, "pending", 10)
        self._pull()
        move = self._line("check").move_id

        self._set("check", status="failed")
        self._pull()

        self.assertFalse(self._line("check"))
        self.assertEqual(move.state, "cancel")

    # ------------------------------------------------------------------
    # Pending line that posts
    # ------------------------------------------------------------------

    def test_posted_amount_is_corrected(self):
        self._txn("card", -40.0, "pending", 10)
        self._txn("wire", 50.0, "sent", 5)
        self._pull()

        self._set("card", status="sent", amount=-45.0)
        self._pull()

        line = self._line("card")
        self.assertEqual(line.amount, -45.0)
        self.assertEqual(self._status(line), "sent")
        self.assertEqual(self._balances(), [(0, -45, -45), (-45, 5, 5)])
        self._assert_valid()
        self.assertIn("Corrected", self._messages(self.provider))

    def test_posted_same_amount_is_only_marked_settled(self):
        self._txn("check", 100.0, "pending", 10)
        self._pull()

        self._set("check", status="sent")
        self._pull()

        line = self._line("check")
        self.assertEqual(line.amount, 100.0)
        self.assertEqual(self._status(line), "sent")
        self.assertNotIn("Corrected", self._messages(self.provider))

        self.lookups.clear()
        self._pull()
        self.assertNotIn("check", self.lookups)

    def test_removal_and_correction_in_one_pull(self):
        self._txn("check", 100.0, "pending", 10)
        self._txn("card", -40.0, "pending", 5)
        self._pull()

        self._set("check", status="failed")
        self._set("card", status="sent", amount=-45.0)
        self._pull()

        self.assertEqual(self._balances(), [(0, -45, -45)])
        self._assert_valid()

    # ------------------------------------------------------------------
    # Left for review
    # ------------------------------------------------------------------

    def _assert_flagged(self, txn_id, status, amount):
        line = self._line(txn_id)
        self.assertTrue(line)
        self.assertEqual(line.amount, amount)
        self.assertEqual(self._status(line), status)
        self.assertIn("Review it by hand", self._messages(self.provider))
        self.assertIn("Review it by hand", self._messages(line.move_id))
        # Flagged once, not on every pull.
        self.lookups.clear()
        self._pull()
        self.assertNotIn(txn_id, self.lookups)

    def test_reconciled_failed_line_is_flagged(self):
        self._txn("check", 100.0, "pending", 10)
        self._pull()
        self._reconcile(self._line("check"))

        self._set("check", status="failed")
        with mute_logger(PROVIDER_LOG):
            self._pull()

        self._assert_flagged("check", "failed", 100.0)
        self.assertIn("already reconciled", self._messages(self.provider))

    def test_partly_reconciled_line_is_flagged(self):
        self._txn("check", 100.0, "pending", 10)
        self._pull()
        line = self._line("check")
        line.move_id.button_draft()
        line.move_id.write(
            {
                "line_ids": [
                    Command.update(self._suspense_line(line).id, {"balance": -60.0}),
                    Command.create(
                        {
                            "name": "part",
                            "account_id": self.revenue.id,
                            "balance": -40.0,
                        }
                    ),
                ]
            }
        )
        line.move_id.action_post()
        self.assertFalse(line.is_reconciled)

        self._set("check", status="failed")
        with mute_logger(PROVIDER_LOG):
            self._pull()

        self._assert_flagged("check", "failed", 100.0)

    def test_reconciled_amount_change_is_flagged(self):
        self._txn("card", -40.0, "pending", 10)
        self._pull()
        self._reconcile(self._line("card"))

        self._set("card", status="sent", amount=-45.0)
        with mute_logger(PROVIDER_LOG):
            self._pull()

        self._assert_flagged("card", "sent", -40.0)

    def test_reversed_line_is_flagged(self):
        self._txn("check", 100.0, "pending", 10)
        self._pull()

        self._set("check", status="reversed")
        with mute_logger(PROVIDER_LOG):
            self._pull()

        self._assert_flagged("check", "reversed", 100.0)

    def test_hand_entered_statement_balance_is_flagged(self):
        self._txn("check", 100.0, "pending", 10)
        self._pull()
        self._line("check").statement_id.balance_end_real = 0.0

        self._set("check", status="failed")
        with mute_logger(PROVIDER_LOG):
            self._pull()

        self._assert_flagged("check", "failed", 100.0)
        self.assertIn("entered by hand", self._messages(self.provider))

    def test_refused_change_is_flagged(self):
        self._txn("check", 100.0, "pending", 10)
        self._pull()
        line = self._line("check")

        self._set("check", status="failed")
        refused = UserError(self.env._("Locked period"))
        with (
            patch.object(type(line), "unlink", side_effect=refused),
            mute_logger(PROVIDER_LOG),
        ):
            self._pull()

        self._assert_flagged("check", "failed", 100.0)
        self.assertIn("Locked period", self._messages(self.provider))
        self.assertEqual(self._balances(), [(0, 100, 100)])

    # ------------------------------------------------------------------
    # Left pending
    # ------------------------------------------------------------------

    def test_still_pending_line_is_rechecked(self):
        self._txn("check", 100.0, "pending", 10)
        self._pull()
        self._pull()
        self.assertIn("check", self.lookups)
        self.assertEqual(self._status(self._line("check")), "pending")

    def test_unknown_status_is_rechecked(self):
        self._txn("check", 100.0, "pending", 10)
        self._pull()
        self._set("check", status="settling")
        self._pull()
        self.lookups.clear()
        self._pull()
        self.assertIn("check", self.lookups)
        self.assertEqual(self._status(self._line("check")), "pending")

    def test_old_pending_lines_are_not_rechecked(self):
        self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.journal.id,
                "date": self.today - timedelta(days=120),
                "amount": 10.0,
                "payment_ref": "old",
                "raw_data": json.dumps({"id": "old", "status": "pending"}),
            }
        )
        with patch.object(type(self.provider), "_mercury_get", side_effect=self._api):
            self.provider._mercury_sync_pending_lines()
        self.assertEqual(self.lookups, [])

    def test_failed_lookup_skips_only_that_line(self):
        self._txn("lost", 10.0, "pending", 10)
        self._txn("check", 100.0, "pending", 10)
        self._pull()
        self.broken.add("lost")
        self._set("check", status="failed")
        self._txn("wire", 50.0, "sent", 5)

        with mute_logger(PROVIDER_LOG):
            self._pull()  # a manual pull: must not raise

        self.assertEqual(self._status(self._line("lost")), "pending")
        self.assertFalse(self._line("check"))
        self.assertTrue(self._line("wire"))
