# Copyright 2020 Florent de Labarre
# Copyright 2022 Therp BV <https://therp.nl>.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
import logging
from unittest import mock

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.base.tests.common import BaseCommon

_logger = logging.getLogger(__name__)

_module_ns = "odoo.addons.account_statement_import_online_ponto"
_interface_class = _module_ns + ".models.ponto_interface" + ".PontoInterface"


# Transactions should be ordered by descending executionDate.
FOUR_TRANSACTIONS = [
    # First transaction will be after date_until.
    {
        "type": "transaction",
        "relationships": {
            "account": {
                "links": {"related": "https://api.myponto.com/accounts/"},
                "data": {
                    "type": "account",
                    "id": "fd3d5b1d-fca9-4310-a5c8-76f2a9dc7c75",
                },
            }
        },
        "id": "1552c32f-e63f-4ce6-a974-f270e6cd53a9",
        "attributes": {
            "valueDate": "2019-12-04T12:30:00.000Z",
            "remittanceInformationType": "unstructured",
            "remittanceInformation": "Arresto Momentum",
            "executionDate": "2019-12-04T10:25:00.000Z",
            "description": "Wire transfer after execution",
            "currency": "EUR",
            "counterpartReference": "BE10325927501996",
            "counterpartName": "Some other customer",
            "amount": 8.95,
        },
    },
    # Next transaction has valueDate before, executionDate after date_until.
    {
        "type": "transaction",
        "relationships": {
            "account": {
                "links": {"related": "https://api.myponto.com/accounts/"},
                "data": {
                    "type": "account",
                    "id": "fd3d5b1d-fca9-4310-a5c8-76f2a9dc7c75",
                },
            }
        },
        "id": "701ab965-21c4-46ca-b157-306c0646e0e2",
        "attributes": {
            "valueDate": "2019-11-18T00:00:00.000Z",
            "remittanceInformationType": "unstructured",
            "remittanceInformation": "Minima vitae totam!",
            "executionDate": "2019-11-20T00:00:00.000Z",
            "description": "Wire transfer",
            "currency": "EUR",
            "counterpartReference": "BE26089479973169",
            "counterpartName": "Osinski Group",
            "amount": 6.08,
        },
    },
    {
        "type": "transaction",
        "relationships": {
            "account": {
                "links": {"related": "https://api.myponto.com/accounts/"},
                "data": {
                    "type": "account",
                    "id": "fd3d5b1d-fca9-4310-a5c8-76f2a9dc7c75",
                },
            }
        },
        "id": "9ac50483-16dc-4a82-aa60-df56077405cd",
        "attributes": {
            "valueDate": "2019-11-04T00:00:00.000Z",
            "remittanceInformationType": "unstructured",
            "remittanceInformation": "Quia voluptatem blanditiis.",
            "executionDate": "2019-11-06T00:00:00.000Z",
            "description": "Wire transfer",
            "currency": "EUR",
            "counterpartReference": "BE97201830401438",
            "counterpartName": "Stokes-Miller",
            "amount": 5.48,
        },
    },
    {
        "type": "transaction",
        "relationships": {
            "account": {
                "links": {"related": "https://api.myponto.com/accounts/"},
                "data": {
                    "type": "account",
                    "id": "fd3d5b1d-fca9-4310-a5c8-76f2a9dc7c75",
                },
            }
        },
        "id": "b21a6c65-1c52-4ba6-8cbc-127d2b2d85ff",
        "attributes": {
            "valueDate": "2019-11-04T00:00:00.000Z",
            "remittanceInformationType": "unstructured",
            "remittanceInformation": "Laboriosam repelo?",
            "executionDate": "2019-11-04T00:00:00.000Z",
            "description": "Wire transfer",
            "currency": "EUR",
            "counterpartReference": "BE10325927501996",
            "counterpartName": "Strosin-Veum",
            "amount": 5.83,
        },
    },
]

EMPTY_TRANSACTIONS = []

EARLY_TRANSACTIONS = [
    # First transaction in october 2019, month before other transactions.
    {
        "type": "transaction",
        "relationships": {
            "account": {
                "links": {"related": "https://api.myponto.com/accounts/"},
                "data": {
                    "type": "account",
                    "id": "fd3d5b1d-fca9-4310-a5c8-76f2a9dc7c75",
                },
            }
        },
        "id": "1552c32f-e63f-4ce6-a974-f270e6cd5301",
        "attributes": {
            "valueDate": "2019-10-04T12:29:00.000Z",
            "remittanceInformationType": "unstructured",
            "remittanceInformation": "Arresto Momentum",
            "executionDate": "2019-10-04T10:24:00.000Z",
            "description": "Wire transfer after execution",
            "currency": "EUR",
            "counterpartReference": "BE10325927501996",
            "counterpartName": "Some other customer",
            "amount": 4.25,
        },
    },
    # Second transaction in september 2019.
    {
        "type": "transaction",
        "relationships": {
            "account": {
                "links": {"related": "https://api.myponto.com/accounts/"},
                "data": {
                    "type": "account",
                    "id": "fd3d5b1d-fca9-4310-a5c8-76f2a9dc7c75",
                },
            }
        },
        "id": "701ab965-21c4-46ca-b157-306c0646e002",
        "attributes": {
            "valueDate": "2019-09-18T01:00:00.000Z",
            "remittanceInformationType": "unstructured",
            "remittanceInformation": "Minima vitae totam!",
            "executionDate": "2019-09-20T01:00:00.000Z",
            "description": "Wire transfer",
            "currency": "EUR",
            "counterpartReference": "BE26089479973169",
            "counterpartName": "Osinski Group",
            "amount": 4.08,
        },
    },
]

transaction_amounts = [5.48, 5.83, 6.08, 8.95]


@tagged("post_install", "-at_install")
class TestAccountStatementImportOnlinePonto(BaseCommon):
    _test_user_groups = None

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
        cls.AccountStatementPull = cls.env["online.bank.statement.pull.wizard"]
        cls.currency_eur.write({"active": True})
        cls.bank_account = cls.ResPartnerBank.create(
            {
                "account_number": "FR0214508000302245362775K46",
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
                "bank_account_id": cls.bank_account.id,
            }
        )
        cls.provider = cls.OnlineBankStatementProvider.create(
            {
                "name": "Ponto Provider",
                "service": "ponto",
                "journal_id": cls.journal.id,
                # To get all the moves in a month at once
                "statement_creation_mode": "monthly",
                "tz": "UTC",
            }
        )
        cls.mock_login = staticmethod(
            lambda: mock.patch(
                _interface_class + "._login",
                return_value={
                    "username": "test_user",
                    "password": "very_secret",
                    "access_token": "abcd1234",
                    "token_expiration": fields.Datetime.to_datetime(
                        "2099-12-31 23:59:59"
                    ),
                },
            )
        )
        cls.mock_set_access_account = staticmethod(
            lambda: mock.patch(
                _interface_class + "._set_access_account",
                return_value=None,
            )
        )
        # return list of transactions on first call, empty list on second call.
        cls.mock_get_transactions = staticmethod(
            lambda: mock.patch(
                _interface_class + "._get_transactions",
                side_effect=[
                    FOUR_TRANSACTIONS,
                    EMPTY_TRANSACTIONS,
                ],
            )
        )
        # return two times list of transactions, empty list on third call.
        cls.mock_get_transactions_multi = staticmethod(
            lambda: mock.patch(
                _interface_class + "._get_transactions",
                side_effect=[
                    FOUR_TRANSACTIONS,
                    EARLY_TRANSACTIONS,
                    EMPTY_TRANSACTIONS,
                ],
            )
        )

    def test_balance_start(self):
        """Test wether end balance of last statement, taken as start balance of new."""
        statement_date = fields.Datetime.to_datetime("2019-11-01")
        data = self._get_statement_line_data(statement_date)
        self.provider.statement_creation_mode = "daily"
        self.provider._create_or_update_statement(
            data, statement_date, fields.Datetime.to_datetime("2019-11-02")
        )
        with (
            self.mock_login(),
            self.mock_set_access_account(),
            self.mock_get_transactions(),
        ):  # noqa: B950
            vals = {
                "date_since": fields.Datetime.to_datetime("2019-11-04"),
                "date_until": fields.Datetime.to_datetime("2019-11-05"),
            }
            wizard = self.AccountStatementPull.with_context(
                active_model=self.provider._name,
                active_id=self.provider.id,
            ).create(vals)
            wizard.action_pull()
            statements = self.AccountBankStatement.search(
                [("journal_id", "=", self.journal.id)], order="name"
            )
            self.assertEqual(len(statements), 2)
            new_statement = statements[1]
            self.assertEqual(len(new_statement.line_ids), 1)
            self.assertEqual(new_statement.balance_start, 100)
            self.assertEqual(new_statement.balance_end, 105.83)

    def test_ponto_execution_date(self):
        with (
            self.mock_login(),
            self.mock_set_access_account(),
            self.mock_get_transactions(),
        ):  # noqa: B950
            # First base selection on execution date.
            self.provider.ponto_date_field = "execution_date"
            statement = self._get_statements_from_wizard()  # Will get 1 statement
            self._check_line_count(statement.line_ids, expected_count=2)
            self._check_statement_amounts(statement, transaction_amounts[:2])

    def test_ponto_value_date(self):
        with (
            self.mock_login(),
            self.mock_set_access_account(),
            self.mock_get_transactions(),
        ):  # noqa: B950
            # First base selection on execution date.
            self.provider.ponto_date_field = "value_date"
            statement = self._get_statements_from_wizard()  # Will get 1 statement
            self._check_line_count(statement.line_ids, expected_count=3)
            self._check_statement_amounts(statement, transaction_amounts[:3])

    def test_ponto_get_transactions_multi(self):
        with (
            self.mock_login(),
            self.mock_set_access_account(),
            self.mock_get_transactions_multi(),
        ):  # noqa: B950
            # First base selection on execution date.
            self.provider.ponto_date_field = "execution_date"
            # Expect statements for october and november.
            statements = self._get_statements_from_wizard(
                expected_statement_count=2,
                date_since=fields.Datetime.to_datetime("2019-09-25"),
            )
            self._check_line_count(statements[0].line_ids, expected_count=1)  # october
            self._check_line_count(statements[1].line_ids, expected_count=2)  # november
            self._check_statement_amounts(statements[0], [4.25])
            self._check_statement_amounts(
                statements[1],
                transaction_amounts[:2],
                expected_balance_end=15.56,  # Includes 4.25 from statement before.
            )

    def test_ponto_scheduled(self):
        with (
            self.mock_login(),
            self.mock_set_access_account(),
            self.mock_get_transactions(),
        ):  # noqa: B950
            # Scheduled should get all transaction, ignoring date_until.
            self.provider.ponto_last_identifier = False
            date_since = fields.Datetime.to_datetime("2019-11-03")
            date_until = fields.Datetime.to_datetime("2019-11-18")
            self.provider.with_context(scheduled=True)._pull(date_since, date_until)
            statements = self._get_statements_from_journal(expected_count=2)
            self._check_line_count(statements[0].line_ids, expected_count=3)
            self._check_statement_amounts(statements[0], transaction_amounts[:3])
            self._check_line_count(statements[1].line_ids, expected_count=1)
            # Expected balance_end will include amounts of previous statement.
            self._check_statement_amounts(
                statements[1], transaction_amounts[3:], expected_balance_end=26.34
            )

    def test_ponto_scheduled_from_identifier(self):
        with (
            self.mock_login(),
            self.mock_set_access_account(),
            self.mock_get_transactions(),
        ):  # noqa: B950
            # Scheduled should get all transactions after last identifier.
            self.provider.ponto_last_identifier = "9ac50483-16dc-4a82-aa60-df56077405cd"
            date_since = fields.Datetime.to_datetime("2019-11-03")
            date_until = fields.Datetime.to_datetime("2019-11-18")
            self.provider.with_context(scheduled=True)._pull(date_since, date_until)
            # First two transactions for statement 0 should have been ignored.
            statements = self._get_statements_from_journal(expected_count=2)
            self._check_line_count(statements[0].line_ids, expected_count=1)
            self._check_statement_amounts(statements[0], transaction_amounts[2:3])
            self._check_line_count(statements[1].line_ids, expected_count=1)
            # Expected balance_end will include amounts of previous statement.
            self._check_statement_amounts(
                statements[1], transaction_amounts[3:], expected_balance_end=15.03
            )

    def _get_statements_from_wizard(self, expected_statement_count=1, date_since=None):
        """Run wizard to pull data and return statement."""
        date_since = (
            date_since if date_since else fields.Datetime.to_datetime("2019-11-03")
        )
        vals = {
            "date_since": date_since,
            "date_until": fields.Datetime.to_datetime("2019-11-18"),
        }
        wizard = self.AccountStatementPull.with_context(
            active_model=self.provider._name,
            active_id=self.provider.id,
        ).create(vals)
        wizard.action_pull()
        return self._get_statements_from_journal(
            expected_count=expected_statement_count
        )

    def _get_statements_from_journal(self, expected_count=0):
        """We only expect statements created by our tests."""
        statements = self.AccountBankStatement.search(
            [("journal_id", "=", self.journal.id)],
            order="date asc",
        )
        self.assertEqual(len(statements), expected_count)
        return statements

    def _check_line_count(self, lines, expected_count=0):
        """Check wether lines contain expected number of transactions.

        If count differs, show the unique id's of lines that are present.
        """
        # If we do not get all lines, show lines we did get:
        line_count = len(lines)
        if line_count != expected_count:
            _logger.info(
                self.env._("Statement contains transactions: %s"),
                " ".join(lines.mapped("unique_import_id")),
            )
        self.assertEqual(line_count, expected_count)

    def _check_statement_amounts(
        self, statement, expected_amounts, expected_balance_end=0.0
    ):
        """Check wether amount in lines and end_balance as expected."""
        sorted_amounts = sorted([round(line.amount, 2) for line in statement.line_ids])
        sorted_expected_amounts = sorted(
            [round(amount, 2) for amount in expected_amounts]
        )
        self.assertEqual(sorted_amounts, sorted_expected_amounts)
        if not expected_balance_end:
            expected_balance_end = sum(expected_amounts)
        self.assertEqual(
            round(statement.balance_end, 2), round(expected_balance_end, 2)
        )

    def _get_statement_line_data(self, statement_date):
        return [
            {
                "payment_ref": "payment",
                "amount": 100,
                "date": statement_date,
                "unique_import_id": str(statement_date),
                "partner_name": "John Doe",
                "account_number": "XX00 0000 0000 0000",
            }
        ], {}

    def test_wizard_action_debug(self):
        """Debug data is returned properly."""
        statement_date = fields.Datetime.to_datetime("2019-11-01")
        data = self._get_statement_line_data(statement_date)
        self.provider.statement_creation_mode = "daily"
        self.provider._create_or_update_statement(
            data, statement_date, fields.Datetime.to_datetime("2019-11-02")
        )
        with (
            self.mock_login(),
            self.mock_set_access_account(),
            self.mock_get_transactions(),
        ):  # noqa: B950
            vals = {
                "date_since": fields.Datetime.to_datetime("2019-11-04"),
                "date_until": fields.Datetime.to_datetime("2019-11-05"),
            }
            wizard = self.AccountStatementPull.with_context(
                active_model=self.provider._name,
                active_id=self.provider.id,
            ).create(vals)
            action = wizard.action_debug()
        debug_wizard = self.env[action["res_model"]].browse(action["res_id"])
        self.assertIn("Laboriosam repelo", debug_wizard.data)

    def test_check_journal_bank_account_configured(self):
        """Test that UserError is raised if journal has no bank account."""
        self.journal.bank_account_id = False
        with self.assertRaises(UserError), self.mock_login():
            self.provider._pull(
                fields.Datetime.to_datetime("2019-11-03"),
                fields.Datetime.to_datetime("2019-11-18"),
            )
