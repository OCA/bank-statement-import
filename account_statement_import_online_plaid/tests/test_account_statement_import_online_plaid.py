# Copyright 2024 Binhex - Adasat Torres de León.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
import datetime
from unittest.mock import MagicMock, patch

from odoo.tests import common

TRANSACTIONS = [
    {
        "account_id": "Qxm5dj75QXuBe5QVPAwbIN1PgEMExnCGroLgv",
        "account_owner": None,
        "amount": 500.0,
        "authorized_date": None,
        "authorized_datetime": None,
        "category": ["Food and Drink", "Restaurants"],
        "category_id": "13005000",
        "check_number": None,
        "counterparties": [],
        "date": datetime.date(2024, 6, 20),
        "datetime": None,
        "iso_currency_code": "USD",
        "location": {
            "address": None,
            "city": None,
            "country": None,
            "lat": None,
            "lon": None,
            "postal_code": None,
            "region": None,
            "store_number": None,
        },
        "logo_url": None,
        "merchant_entity_id": None,
        "merchant_name": None,
        "name": "Tectra Inc",
        "payment_channel": "in store",
        "payment_meta": {
            "by_order_of": None,
            "payee": None,
            "payer": None,
            "payment_method": None,
            "payment_processor": None,
            "ppd_id": None,
            "reason": None,
            "reference_number": None,
        },
        "pending": False,
        "pending_transaction_id": None,
        "personal_finance_category": {
            "confidence_level": "LOW",
            "detailed": "ENTERTAINMENT_SPORTING_EVENTS_AMUSEMENT_PARKS_AND_MUSEUMS",
            "primary": "ENTERTAINMENT",
        },
        "transaction_code": None,
        "transaction_id": "Mro5zaR59jCV95J8gNedi4LjoLE76qCL6MMEe",
        "transaction_type": "place",
        "unofficial_currency_code": None,
        "website": None,
    },
    {
        "account_id": "Qxm5dj75QXuBe5QVPAwbIN1PgEMExnCGroLgv",
        "account_owner": None,
        "amount": 30.0,
        "authorized_date": None,
        "authorized_datetime": None,
        "category": ["Food and Drink", "Restaurants"],
        "category_id": "13005000",
        "check_number": None,
        "counterparties": [],
        "date": datetime.date(2024, 5, 7),
        "datetime": None,
        "iso_currency_code": "USD",
        "location": {
            "address": None,
            "city": None,
            "country": None,
            "lat": None,
            "lon": None,
            "postal_code": None,
            "region": None,
            "store_number": None,
        },
        "logo_url": None,
        "merchant_entity_id": None,
        "merchant_name": None,
        "name": "Tectra Inc 2",
        "payment_channel": "in store",
        "payment_meta": {
            "by_order_of": None,
            "payee": None,
            "payer": None,
            "payment_method": None,
            "payment_processor": None,
            "ppd_id": None,
            "reason": None,
            "reference_number": None,
        },
        "pending": False,
        "pending_transaction_id": None,
        "personal_finance_category": {
            "confidence_level": "LOW",
            "detailed": "ENTERTAINMENT_SPORTING_EVENTS_AMUSEMENT_PARKS_AND_MUSEUMS",
            "primary": "ENTERTAINMENT",
        },
        "transaction_code": None,
        "transaction_id": "Mro5zaR59jCV95J8gNedi4LjoLE76qCL6MMEu",
        "transaction_type": "place",
        "unofficial_currency_code": None,
        "website": None,
    },
]

EMPTY_TRANSACTIONS = []


class TestAccountStatementImportOnlinePlaid(common.TransactionCase):
    post_install = True

    def setUp(self):
        super().setUp()

        self.now = datetime.datetime.now()
        self.currency_eur = self.env.ref("base.EUR")
        self.currency_usd = self.env.ref("base.USD")
        self.AccountJournal = self.env["account.journal"]
        self.ResPartnerBank = self.env["res.partner.bank"]
        self.OnlineBankStatementProvider = self.env["online.bank.statement.provider"]
        self.AccountBankStatement = self.env["account.bank.statement"]
        self.AccountBankStatementLine = self.env["account.bank.statement.line"]
        self.AccountStatementPull = self.env["online.bank.statement.pull.wizard"]

        self.currency_eur.write({"active": True})

        self.bank_account = self.ResPartnerBank.create(
            {
                "acc_number": "FR0214508000302245362775K46",
                "partner_id": self.env.user.company_id.partner_id.id,
            }
        )
        self.journal = self.AccountJournal.create(
            {
                "name": "Bank",
                "type": "bank",
                "code": "BANK",
                "currency_id": self.currency_eur.id,
                "bank_statements_source": "online",
                "bank_account_id": self.bank_account.id,
            }
        )
        self.provider = self.OnlineBankStatementProvider.create(
            {
                "name": "plaid Provider",
                "service": "plaid",
                "username": "username",
                "password": "password",
                "plaid_host": "sandbox",
                "plaid_access_token": "access_token",
                "journal_id": self.journal.id,
                # To get all the moves in a month at once
                "statement_creation_mode": "monthly",
            }
        )

    @patch("plaid.api.plaid_api.PlaidApi.transactions_get")
    def test_import_online_bank_statement_plaid(self, trasactions_get):
        trasactions_get.return_value = {
            "transactions": TRANSACTIONS,
            "total_transactions": len(TRANSACTIONS),
        }
        vals = {
            "date_since": datetime.datetime(2024, 5, 1),
            "date_until": datetime.datetime(2024, 6, 30),
        }
        wizard = (
            self.env["online.bank.statement.pull.wizard"]
            .with_context(
                active_model="account.journal",
                active_id=self.journal.id,
            )
            .create(vals)
        )
        wizard.action_pull()
        statements = self.env["account.bank.statement"].search(
            [("journal_id", "=", self.journal.id)]
        )
        self.assertEqual(len(statements), 2)
        lines = statements.line_ids
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0].amount, -500.0)
        self.assertEqual(lines[1].amount, -30.0)

    def _plaid_accounts(self, *accounts):
        return MagicMock(
            to_dict=lambda: {
                "accounts": [
                    {
                        "account_id": account_id,
                        "name": name,
                        "mask": mask,
                        "type": account_type,
                        "subtype": subtype,
                    }
                    for account_id, name, mask, account_type, subtype in accounts
                ]
            }
        )

    CHECKING = ("acc_checking", "Plaid Checking", "0000", "depository", "checking")
    CARD = ("acc_card", "Plaid Credit Card", "3333", "credit", "credit card")

    @patch("plaid.api.plaid_api.PlaidApi.transactions_get")
    def test_pull_asks_plaid_for_the_account_of_the_provider(self, transactions_get):
        transactions_get.return_value = {
            "transactions": TRANSACTIONS,
            "total_transactions": len(TRANSACTIONS),
        }
        self.provider.plaid_account_id = "acc_checking"
        self.provider._pull(
            datetime.datetime(2024, 5, 1), datetime.datetime(2024, 5, 31)
        )
        options = transactions_get.call_args.args[0].options.to_dict()
        self.assertEqual(options["account_ids"], ["acc_checking"])

    @patch("plaid.api.plaid_api.PlaidApi.transactions_get")
    def test_pull_without_account_asks_for_all(self, transactions_get):
        transactions_get.return_value = {
            "transactions": TRANSACTIONS,
            "total_transactions": len(TRANSACTIONS),
        }
        self.provider._pull(
            datetime.datetime(2024, 5, 1), datetime.datetime(2024, 5, 31)
        )
        options = transactions_get.call_args.args[0].options.to_dict()
        self.assertNotIn("account_ids", options)

    @patch("plaid.api.plaid_api.PlaidApi.accounts_get")
    @patch("plaid.api.plaid_api.PlaidApi.item_public_token_exchange")
    def test_link_with_one_account_keeps_it(self, token_exchange, accounts_get):
        token_exchange.return_value = {"access_token": "new_access_token"}
        accounts_get.return_value = self._plaid_accounts(self.CHECKING)
        self.provider.plaid_create_access_token("public_token", self.provider.id)
        self.assertEqual(self.provider.plaid_access_token, "new_access_token")
        self.assertEqual(self.provider.plaid_account_id, "acc_checking")

    @patch("plaid.api.plaid_api.PlaidApi.accounts_get")
    @patch("plaid.api.plaid_api.PlaidApi.item_public_token_exchange")
    def test_link_with_several_accounts_keeps_the_current_one(
        self, token_exchange, accounts_get
    ):
        # A pull with the account of a previous link fails on Plaid's side,
        # which is better than silently importing every account.
        token_exchange.return_value = {"access_token": "new_access_token"}
        accounts_get.return_value = self._plaid_accounts(self.CHECKING, self.CARD)
        self.provider.plaid_account_id = "acc_of_the_previous_link"
        self.provider.plaid_create_access_token("public_token", self.provider.id)
        self.assertEqual(self.provider.plaid_account_id, "acc_of_the_previous_link")

    @patch("plaid.api.plaid_api.PlaidApi.accounts_get")
    def test_select_account(self, accounts_get):
        accounts_get.return_value = self._plaid_accounts(self.CHECKING, self.CARD)
        action = self.provider.action_select_plaid_account()
        lines = self.env[action["res_model"]].search(action["domain"])
        self.assertEqual(lines.mapped("plaid_account_id"), ["acc_checking", "acc_card"])
        self.assertEqual(lines[1].display_name, "Plaid Credit Card ••3333")
        lines[1].action_select()
        self.assertEqual(self.provider.plaid_account_id, "acc_card")

    def test_get_services(self):
        services = self.provider._get_available_services()
        self.assertTrue(services)
        self.assertIn(("plaid", "Plaid.com"), services)

    @patch("plaid.api.plaid_api.PlaidApi.link_token_create")
    def test_action_sycn_with_plaid(self, link_token_create):
        link_token_create.return_value = MagicMock(
            to_dict=lambda: {"link_token": "isalinktoken", "expiration": "isadate"}
        )
        action = self.provider.action_sync_with_plaid()
        self.assertTrue(action)
        self.assertEqual(action["type"], "ir.actions.client")
        self.assertEqual(action["tag"], "plaid_login")
        self.assertEqual(action["params"]["token"], "isalinktoken")
