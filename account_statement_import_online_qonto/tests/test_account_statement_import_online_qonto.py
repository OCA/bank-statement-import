# Copyright 2020 Florent de Labarre
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import json
from datetime import datetime
from unittest import mock

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase

_module_ns = "odoo.addons.account_statement_import_online_qonto"
_requests_get = _module_ns + ".models.online_bank_statement_provider_qonto.requests.get"
_provider_class = (
    _module_ns
    + ".models.online_bank_statement_provider_qonto"
    + ".OnlineBankStatementProviderQonto"
)


class TestAccountStatementImportOnlineQonto(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.now = fields.Datetime.now()
        cls.currency_eur = cls.env.ref("base.EUR")
        cls.currency_usd = cls.env.ref("base.USD")
        cls.AccountJournal = cls.env["account.journal"]
        cls.ResPartnerBank = cls.env["res.partner.bank"]
        cls.OnlineBankStatementProvider = cls.env["online.bank.statement.provider"]
        cls.AccountBankStatement = cls.env["account.bank.statement"]
        cls.AccountBankStatementLine = cls.env["account.bank.statement.line"]
        cls.currency_eur.write({"active": True})
        cls.bank_account = cls.ResPartnerBank.create(
            {
                "acc_number": "FR0214508000302245362775K46",
                "partner_id": cls.env.user.company_id.partner_id.id,
            }
        )
        cls.journal = cls.AccountJournal.create(
            {
                "name": "Bank",
                "type": "bank",
                "code": "BANK",
                "currency_id": cls.currency_eur.id,
                "bank_statements_source": "online",
                "online_bank_statement_provider": "qonto",
                "bank_account_id": cls.bank_account.id,
            }
        )
        cls.provider = cls.journal.online_bank_statement_provider_id

    def mock_slug(self):
        return mock.patch(
            _provider_class + "._qonto_get_bank_account_ids",
            return_value={
                "FR0214508000302245362775K46": "018f71db-c635-78b5-b90a-ea05de98c2bf"
            },
        )

    def mock_transaction(self):
        return mock.patch(
            _provider_class + "._qonto_get_transactions",
            return_value={
                "transactions": [
                    {
                        "transaction_id": "qonto-1234-1-transaction-3",
                        "amount": 1200.0,
                        "amount_cents": 120000,
                        "attachment_ids": [],
                        "local_amount": 1200.0,
                        "local_amount_cents": 120000,
                        "side": "credit",
                        "operation_type": "income",
                        "currency": "EUR",
                        "local_currency": "EUR",
                        "label": "INVOICE A",
                        "settled_at": "2020-04-16T07:01:55.503Z",
                        "emitted_at": "2020-04-16T05:01:55.000Z",
                        "updated_at": "2020-04-16T07:04:02.792Z",
                        "status": "completed",
                        "note": None,
                        "reference": "Ref 1233",
                        "vat_amount": None,
                        "vat_amount_cents": None,
                        "vat_rate": None,
                        "initiator_id": None,
                        "label_ids": [],
                        "attachment_lost": False,
                        "attachment_required": True,
                    },
                    {
                        "transaction_id": "qonto-1234-1-transaction-2",
                        "amount": 1128.36,
                        "amount_cents": 112836,
                        "attachment_ids": [],
                        "local_amount": 1128.36,
                        "local_amount_cents": 112836,
                        "side": "debit",
                        "operation_type": "transfer",
                        "currency": "EUR",
                        "local_currency": "EUR",
                        "label": "BILL A",
                        "settled_at": "2020-04-16T07:00:30.979Z",
                        "emitted_at": "2020-04-15T18:22:30.296Z",
                        "updated_at": "2020-04-16T07:03:01.125Z",
                        "status": "completed",
                        "note": None,
                        "reference": "Invoice",
                        "vat_amount": None,
                        "vat_amount_cents": None,
                        "vat_rate": None,
                        "initiator_id": "9b783957-85a6-404a-8320-a298781cb5fa",
                        "label_ids": [],
                        "attachment_lost": False,
                        "attachment_required": True,
                    },
                ],
                "meta": {
                    "current_page": 1,
                    "next_page": None,
                    "prev_page": None,
                    "total_pages": 1,
                    "total_count": 2,
                    "per_page": 100,
                },
            },
        )

    def test_qonto(self):
        with self.mock_transaction(), self.mock_slug():
            lines, statement_values = self.provider._obtain_statement_data(
                datetime(2020, 4, 15),
                datetime(2020, 4, 17),
            )

        self.assertEqual(len(lines), 2)

    def test_qonto_bank_account_ids(self):
        self.provider.write({"username": "login", "password": "key"})
        response = mock.Mock(
            status_code=200,
            text=json.dumps(
                {
                    "organization": {
                        "bank_accounts": [
                            {
                                "id": "018f71db-c635-78b5-b90a-ea05de98c2bf",
                                "iban": "FR02 1450 8000 3022 4536 2775 K46",
                            }
                        ]
                    }
                }
            ),
        )
        with mock.patch(_requests_get, return_value=response) as get:
            res = self.provider._qonto_get_bank_account_ids()
        get.assert_called_once_with(
            "https://thirdparty.qonto.com/v2/organization",
            headers={"Authorization": "login:key"},
            timeout=10,
        )
        self.assertEqual(
            res,
            {"FR0214508000302245362775K46": "018f71db-c635-78b5-b90a-ea05de98c2bf"},
        )

    def test_qonto_bank_account_ids_error(self):
        self.provider.write({"username": "login", "password": "key"})
        response = mock.Mock(status_code=401, text="Unauthorized")
        with mock.patch(_requests_get, return_value=response):
            with self.assertRaisesRegex(UserError, "401"):
                self.provider._qonto_get_bank_account_ids()

    def test_qonto_transactions_new_year(self):
        # Daily statement of January 1st in Europe/Paris, pulled that morning
        self.provider.write({"username": "login", "password": "key"})
        responses = [
            mock.Mock(
                status_code=200,
                text=json.dumps(
                    {
                        "transactions": [{"transaction_id": tid}],
                        "meta": {"total_pages": 2},
                    }
                ),
            )
            for tid in ("t1", "t2")
        ]
        with (
            mock.patch(_requests_get, side_effect=responses) as get,
            mock.patch.object(
                fields.Datetime, "now", return_value=datetime(2027, 1, 1, 9, 0)
            ),
        ):
            transactions = self.provider._qonto_obtain_transactions(
                "018f71db-c635-78b5-b90a-ea05de98c2bf",
                datetime(2026, 12, 31, 23, 0),
                datetime(2027, 1, 1, 23, 0),
            )
        self.assertEqual([t["transaction_id"] for t in transactions], ["t1", "t2"])
        self.assertEqual(get.call_count, 2)
        self.assertEqual(
            get.call_args.args[0], "https://thirdparty.qonto.com/v2/transactions"
        )
        self.assertEqual(
            get.call_args.kwargs["params"],
            {
                "iban": "FR0214508000302245362775K46",
                "bank_account_id": "018f71db-c635-78b5-b90a-ea05de98c2bf",
                "settled_at_from": "2026-12-31T23:00:00Z",
                "settled_at_to": "2027-01-01T09:00:00Z",
                "current_page": 2,
            },
        )
