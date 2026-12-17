# Copyright 2026 Bernat Obrador(APSL-Nagarro)<bernat.obrador@nagarro.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from datetime import date, datetime, timedelta
from unittest.mock import Mock, patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged
from odoo.tests.common import new_test_user
from odoo.tools import mute_logger


@tagged("post_install", "-at_install")
class TestEnableBanking(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref("base.EUR").active = True
        bank = cls.env["res.partner.bank"].create(
            {
                "acc_number": "NL77ABNA0574908765",
                "partner_id": cls.env.company.partner_id.id,
                "company_id": cls.env.company.id,
            }
        )
        suspense = cls.env["account.account"].create(
            {"name": "EB Suspense", "code": "EB99100", "account_type": "asset_current"}
        )
        journal = cls.env["account.journal"].create(
            {
                "name": "Enable Banking Test",
                "code": "EBT",
                "suspense_account_id": suspense.id,
                "type": "bank",
                "bank_account_id": bank.id,
                "currency_id": cls.env.ref("base.EUR").id,
                "bank_statements_source": "online",
                "online_bank_statement_provider": "enable_banking",
            }
        )
        cls.provider = journal.online_bank_statement_provider_id
        cls.application = cls.env["enable.banking.application"].create(
            {
                "name": "Test application",
                "company_id": cls.env.company.id,
                "application_id": "test-app",
                "private_key": "test-key",
            }
        )
        cls.provider.write(
            {
                "tz": "Europe/Madrid",
                "create_statement": True,
                "statement_creation_mode": "daily",
                "enable_banking_app_id": cls.application.id,
                "enable_banking_country_id": cls.env.ref("base.es").id,
                "enable_banking_psu_type": "personal",
            }
        )
        cls.session = (
            cls.env["enable.banking.session"]
            .sudo()
            .create(
                {
                    "application_id": cls.application.id,
                    "remote_id": "initial-session",
                    "bank": "Demo",
                    "country_id": cls.env.ref("base.es").id,
                    "psu_type": "personal",
                    "expiration": datetime.now() + timedelta(days=30),
                    "accounts": [
                        {"iban": bank.sanitized_acc_number, "uid": "test-account"}
                    ],
                }
            )
        )
        cls.provider._enable_banking_attach(cls.session)
        cls.transaction = {
            "entry_reference": "ref-1",
            "transaction_id": "unstable",
            "status": "BOOK",
            "booking_date": "2026-01-01",
            "credit_debit_indicator": "DBIT",
            "transaction_amount": {"amount": "12.50", "currency": "EUR"},
            "creditor": {"name": "Supplier"},
            "remittance_information": ["Invoice 1"],
        }

    def test_prepare_line(self):
        line = self.provider._enable_banking_prepare_line(self.transaction)
        self.assertEqual(line["amount"], -12.5)
        self.assertEqual(line["payment_ref"], "Invoice 1")
        self.assertEqual(line["date"], datetime(2025, 12, 31, 23))
        self.assertEqual(
            line["unique_import_id"],
            self.provider._enable_banking_prepare_line(
                dict(self.transaction, transaction_id="changed")
            )["unique_import_id"],
        )

    def test_missing_reference(self):
        with self.assertRaises(UserError):
            self.provider._enable_banking_prepare_line(
                dict(self.transaction, entry_reference=None)
            )

    def test_pagination(self):
        with patch.object(
            type(self.provider),
            "_enable_banking_request",
            side_effect=[
                {"transactions": [self.transaction], "continuation_key": "next"},
                {"transactions": [self.transaction]},
            ],
        ) as request:
            result = list(
                self.provider._enable_banking_transactions(
                    date(2026, 1, 1), date(2026, 1, 2)
                )
            )
        self.assertEqual(len(result), 2)
        self.assertEqual(request.call_count, 2)
        self.assertNotIn("continuation_key", request.call_args_list[0].kwargs["params"])
        self.assertEqual(request.call_args.kwargs["params"]["continuation_key"], "next")

    def test_booked_only_and_duplicate(self):
        with patch.object(
            type(self.provider),
            "_enable_banking_transactions",
            return_value=[
                self.transaction,
                self.transaction,
                dict(self.transaction, status="PDNG"),
            ],
        ):
            lines, _ = self.provider._obtain_statement_data(
                datetime(2025, 12, 31, 23), datetime(2026, 1, 1, 23)
            )
        self.assertEqual(len(lines), 1)

    def test_expired(self):
        self.provider.sudo().enable_banking_expiration = datetime(2020, 1, 1)
        with self.assertRaises(UserError):
            self.provider._obtain_statement_data(
                datetime(2026, 1, 1), datetime(2026, 1, 2)
            )

    def test_pull_twice(self):
        import json
        from pathlib import Path

        data = json.loads(Path(__file__).with_name("mock_aspsp.json").read_text())
        account = data["accounts"][0]
        self.provider.journal_id.bank_account_id.acc_number = account["info"][
            "account_id"
        ]["iban"]
        self.session.sudo().accounts = [
            {"iban": self.provider.account_number, "uid": "test-account"}
        ]
        self.provider._enable_banking_attach(self.session)
        transactions = account["transactions"]
        pages = [
            {"transactions": transactions[:10], "continuation_key": "more"},
            {"transactions": transactions[10:]},
        ]
        with patch.object(
            type(self.provider), "_enable_banking_request", side_effect=pages * 2
        ) as request:
            for _run in range(2):
                self.provider._pull(
                    datetime(2026, 12, 10, 0), datetime(2026, 12, 10, 23)
                )
                lines = self.env["account.bank.statement.line"].search(
                    [("journal_id", "=", self.provider.journal_id.id)]
                )
                self.assertEqual(len(lines), 12)
                self.assertEqual(sum(lines.mapped("amount")), 1000)
                self.assertEqual(set(lines.mapped("date")), {date(2026, 12, 10)})
                self.assertEqual(len(lines.statement_id), 1)
            self.assertEqual(request.call_count, 4)

    def test_select_and_authorize(self):
        self.provider.write(
            {
                "enable_banking_country_id": self.env.ref("base.es").id,
                "enable_banking_psu_type": "personal",
            }
        )
        banks = {
            "aspsps": [
                {
                    "name": "Demo",
                    "psu_types": ["personal"],
                    "country": "ES",
                    "maximum_consent_validity": 86400,
                }
            ]
        }
        result = {
            "session_id": "mock-session",
            "access": {"valid_until": "2030-01-01T10:00:00+01:00"},
            "accounts": [
                {"uid": "other", "account_id": {"iban": None}},
                {
                    "uid": "my-account",
                    "account_id": {"iban": self.provider.account_number},
                },
            ],
            "aspsp": {"name": "Demo", "country": "ES"},
        }
        with patch.object(
            type(self.provider),
            "_enable_banking_request",
            side_effect=[banks, banks, {"url": "https://example.org/demo"}, result],
        ) as client:
            action = self.provider.action_enable_banking_select_bank()
            wizard = self.env[action["res_model"]].browse(action["res_id"])
            wizard.bank_id = wizard.line_ids
            self.assertEqual(wizard.action_connect()["url"], "https://example.org/demo")
            self.assertEqual(
                client.call_args.kwargs["json"]["redirect_url"],
                self.application.redirect_url,
            )
            with patch.object(type(self.session), "_revoke") as revoke:
                self.provider._enable_banking_finish_authorization("sample-code")
                revoke.assert_called_once()
        self.assertEqual(self.provider.enable_banking_account_id, "my-account")
        self.assertEqual(
            self.provider.enable_banking_expiration, datetime(2030, 1, 1, 9)
        )

    def test_timezone_periods(self):
        for local, utc in (
            (datetime(2026, 12, 10), datetime(2026, 12, 9, 23)),
            (datetime(2026, 3, 29), datetime(2026, 3, 28, 23)),
            (datetime(2026, 3, 30), datetime(2026, 3, 29, 22)),
        ):
            self.assertEqual(self.provider._provider_tz_to_utc(local), utc)
            self.assertEqual(self.provider._utc_to_provider_tz(utc), local)

    def test_pull_creates_statement(self):
        with patch.object(
            type(self.provider),
            "_enable_banking_transactions",
            return_value=[self.transaction],
        ):
            self.provider._pull(datetime(2026, 1, 1, 0), datetime(2026, 1, 1, 23))
        lines = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.provider.journal_id.id)]
        )
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines.date, date(2026, 1, 1))
        self.assertTrue(lines.statement_id)

    def test_pull_multiple_daily_statements_single_request(self):
        transactions = [
            dict(
                self.transaction,
                entry_reference=f"ref-{day}",
                booking_date=f"2026-03-{day}",
            )
            for day in (28, 29, 30)
        ]
        # Europe/Madrid changes to summer time during this period.
        with patch.object(
            type(self.provider),
            "_enable_banking_request",
            return_value={"transactions": transactions},
        ) as client:
            self.provider._pull(datetime(2026, 3, 27, 23), datetime(2026, 3, 30, 22))
        client.assert_called_once()
        self.assertEqual(
            client.call_args.args[0], "/accounts/test-account/transactions"
        )
        self.assertEqual(
            client.call_args.kwargs["params"],
            {
                "date_from": "2026-03-28",
                "date_to": "2026-03-30",
                "transaction_status": "BOOK",
            },
        )
        lines = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.provider.journal_id.id)]
        )
        self.assertEqual(len(lines), 3)
        self.assertEqual(len(lines.statement_id), 3)
        self.assertEqual(
            set(lines.mapped("date")),
            {date(2026, 3, day) for day in (28, 29, 30)},
        )
        for line in lines:
            self.assertEqual(
                line.statement_id.name,
                f"{self.provider.journal_id.code}/{line.date.isoformat()}",
            )

    def test_pull_debug_grouping(self):
        transactions = [
            dict(
                self.transaction,
                entry_reference=f"ref-{booking_date}",
                booking_date=booking_date,
            )
            for booking_date in ("2026-01-31", "2026-02-01", "2026-02-02")
        ]
        for mode, expected_sizes in (
            ("daily", [1, 1, 1]),
            ("weekly", [2, 1]),
            ("monthly", [1, 2]),
        ):
            with self.subTest(mode=mode):
                self.provider.statement_creation_mode = mode
                with patch.object(
                    type(self.provider),
                    "_enable_banking_request",
                    return_value={"transactions": transactions},
                ) as client:
                    data = self.provider.with_context(
                        account_statement_online_import_debug=True
                    )._pull(
                        datetime(2026, 1, 30, 23),
                        datetime(2026, 2, 2, 23),
                    )
                client.assert_called_once()
                groups = data[::2]
                self.assertEqual(
                    [len(group) for group in groups if group],
                    expected_sizes,
                )
                self.assertEqual(sum(map(len, groups)), 3)
                self.assertEqual(
                    self.env["account.bank.statement.line"].search_count(
                        [("journal_id", "=", self.provider.journal_id.id)]
                    ),
                    0,
                )

    @mute_logger(
        "odoo.addons.account_statement_import_online.models.online_bank_statement_provider"
    )
    def test_scheduled_failed_pull_keeps_period(self):
        start = datetime(2025, 12, 31, 23)
        end = datetime(2026, 1, 3, 23)
        self.provider.write({"last_successful_run": start, "next_run": end})
        with patch.object(
            type(self.provider),
            "_enable_banking_request",
            side_effect=UserError("Enable Banking rate limit reached."),
        ) as client:
            self.provider.with_context(scheduled=True)._pull(start, end)
        client.assert_called_once()
        self.assertEqual(self.provider.last_successful_run, start)
        self.assertGreater(self.provider.next_run, end)
        self.assertEqual(
            self.env["account.bank.statement.line"].search_count(
                [("journal_id", "=", self.provider.journal_id.id)]
            ),
            0,
        )

    def test_reuse_and_disconnect(self):
        second_bank = self.env["res.partner.bank"].create(
            {
                "acc_number": "ES9121000418450200051332",
                "partner_id": self.env.company.partner_id.id,
                "company_id": self.env.company.id,
            }
        )
        journal = self.env["account.journal"].create(
            {
                "name": "Second bank",
                "code": "EB2",
                "type": "bank",
                "bank_account_id": second_bank.id,
                "suspense_account_id": self.provider.journal_id.suspense_account_id.id,
                "currency_id": self.env.ref("base.EUR").id,
                "bank_statements_source": "online",
                "online_bank_statement_provider": "enable_banking",
            }
        )
        second = journal.online_bank_statement_provider_id
        second.write(
            {
                "enable_banking_app_id": self.application.id,
                "enable_banking_country_id": self.env.ref("base.es").id,
                "enable_banking_psu_type": "personal",
            }
        )
        self.session.sudo().accounts = self.session.sudo().accounts + [
            {"iban": second.account_number, "uid": "second-account"}
        ]
        second.action_enable_banking_reuse_session()
        self.assertEqual(second.enable_banking_account_id, "second-account")
        self.assertEqual(second.enable_banking_session_ref, self.session)
        with patch.object(type(self.application), "_request") as request:
            self.provider.action_enable_banking_disconnect()
            request.assert_not_called()
            self.assertEqual(second.enable_banking_session_ref, self.session)
            second.action_enable_banking_disconnect()
            request.assert_called_once_with(
                "/sessions/initial-session", method="DELETE", allow_not_found=True
            )
        self.assertTrue(self.session.revoked)

    def test_http_errors(self):
        for status in (400, 401, 403, 429, 500):
            response = Mock(status_code=status)
            response.json.return_value = {"code": "TEST_ERROR"}
            with (
                patch.object(type(self.application), "_token", return_value="token"),
                patch(
                    "odoo.addons.account_statement_import_online_enable_banking.models.enable_banking_application.requests.request",
                    return_value=response,
                ),
                self.assertRaises(UserError),
            ):
                self.application._request("/aspsps")

    def test_expiry_notification(self):
        self.provider.sudo().enable_banking_expiration = datetime.now() + timedelta(
            days=2
        )
        self.provider._enable_banking_notify_expiring()
        self.assertTrue(self.provider.enable_banking_expiry_notified)

    def test_cross_company_application(self):
        other = self.env["res.company"].create({"name": "Other EB company"})
        app = self.application.copy(
            {"company_id": other.id, "application_id": "other", "private_key": "test"}
        )
        self.provider.enable_banking_app_id = app
        with self.assertRaises(UserError):
            self.provider._enable_banking_check_configuration()

    def test_account_user_cannot_read_private_key(self):
        user = new_test_user(
            self.env,
            login="enable_banking_account_user",
            groups="account.group_account_user",
        )
        application = self.application.with_user(user)
        self.assertEqual(application.name, self.application.name)
        with self.assertRaises(AccessError):
            application.read(["private_key"])
        with self.assertRaises(AccessError):
            application.write({"name": "Changed"})
        with self.assertRaises(AccessError):
            self.provider.with_user(user).write({"enable_banking_account_id": "forged"})

    def test_scheduled_import(self):
        self.provider.next_run = datetime(2026, 1, 1, 23)
        with patch.object(
            type(self.provider),
            "_enable_banking_transactions",
            return_value=[self.transaction],
        ):
            self.provider.with_context(scheduled=True)._pull(
                datetime(2026, 1, 1), self.provider.next_run
            )
        self.assertEqual(self.provider.last_successful_run, datetime(2026, 1, 1, 23))
        self.assertGreater(self.provider.next_run, self.provider.last_successful_run)
        lines = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.provider.journal_id.id)]
        )
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines.statement_id)

    def test_jwt_signature(self):
        import jwt
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.application.private_key = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
        token = self.application._token()
        self.assertEqual(jwt.get_unverified_header(token)["kid"], "test-app")
        payload = jwt.decode(
            token,
            key.public_key(),
            algorithms=["RS256"],
            audience="api.enablebanking.com",
            issuer="enablebanking.com",
        )
        self.assertEqual(payload["exp"] - payload["iat"], 300)

    def test_repeated_continuation_key(self):
        with (
            patch.object(
                type(self.provider),
                "_enable_banking_request",
                return_value={
                    "transactions": [self.transaction],
                    "continuation_key": "same",
                },
            ),
            self.assertRaises(UserError),
        ):
            list(
                self.provider._enable_banking_transactions(
                    date(2026, 1, 1), date(2026, 1, 2)
                )
            )

    def test_revoke_shared_session(self):
        with patch.object(type(self.application), "_request") as request:
            self.session.action_revoke()
            request.assert_called_once_with(
                "/sessions/initial-session",
                method="DELETE",
                allow_not_found=True,
            )
        self.assertTrue(self.session.revoked)
        with self.assertRaises(UserError):
            self.provider._obtain_statement_data(
                datetime(2026, 1, 1), datetime(2026, 1, 2)
            )
