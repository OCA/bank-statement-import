# Copyright 2019-2020 Brainbean Apps (https://brainbeanapps.com)
# Copyright 2019-2020 Dataplug (https://dataplug.io)
# Copyright 2022-2023 Therp BV (https://therp.nl)
# Copyright 2026 Ryan Duguid <ryan@duguid.com.au>
# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
import logging
from datetime import date
from unittest import mock
from urllib.error import HTTPError

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.modules import neutralize
from odoo.orm.model_classes import add_to_registry
from odoo.tests import common, freeze_time
from odoo.tools import mute_logger

_logger = logging.getLogger(__name__)


mock_obtain_statement_data = (
    "odoo.addons.account_statement_import_online.tests."
    + "online_bank_statement_provider_dummy.OnlineBankStatementProviderDummy."
    + "_obtain_statement_data"
)


class TestAccountBankAccountStatementImportOnline(common.TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        # Load fake model
        from .online_bank_statement_provider_dummy import (
            OnlineBankStatementProviderDummy,
        )

        add_to_registry(cls.registry, OnlineBankStatementProviderDummy)
        cls.registry._setup_models__(cls.env.cr, ["online.bank.statement.provider"])
        cls.registry.init_models(
            cls.env.cr, ["online.bank.statement.provider"], {"models_to_check": True}
        )

        cls.env.user.tz = "UTC"
        cls.now = fields.Datetime.now()
        cls.AccountAccount = cls.env["account.account"]
        cls.AccountJournal = cls.env["account.journal"]
        cls.OnlineBankStatementProvider = cls.env["online.bank.statement.provider"]
        cls.OnlineBankStatementPullWizard = cls.env["online.bank.statement.pull.wizard"]
        cls.AccountBankStatement = cls.env["account.bank.statement"]
        cls.AccountBankStatementLine = cls.env["account.bank.statement.line"]

        cls.suspense_account = cls.AccountAccount.create(
            {
                "name": "Bank Suspense Account",
                "code": "1014020",
                "account_type": "asset_current",
            }
        )

        cls.journal = cls.AccountJournal.create(
            {
                "name": "Bank",
                "type": "bank",
                "code": "BANK",
                "bank_statements_source": "online",
                "suspense_account_id": cls.suspense_account.id,
            }
        )
        cls.provider = cls.OnlineBankStatementProvider.create(
            {
                "name": "Dummy Provider",
                "service": "dummy",
                "journal_id": cls.journal.id,
                "statement_creation_mode": "daily",
            }
        )

    def test_pull_mode_daily(self):
        self.provider.statement_creation_mode = "daily"
        self.provider.with_context(step={"hours": 2})._pull(
            self.now - relativedelta(days=1),
            self.now,
        )
        self._getExpectedStatements(2)

    def test_pull_mode_weekly(self):
        self.provider.statement_creation_mode = "weekly"
        self.provider.with_context(step={"hours": 8})._pull(
            self.now - relativedelta(weeks=1),
            self.now,
        )
        self._getExpectedStatements(2)

    def test_pull_mode_monthly(self):
        self.provider.statement_creation_mode = "monthly"
        self.provider.with_context(step={"hours": 8})._pull(
            self.now - relativedelta(months=1),
            self.now,
        )
        self._getExpectedStatements(2)

    @freeze_time("2026-08-29 12:00:00")
    def test_pull_scheduled(self):
        now = fields.Datetime.now()
        self.provider.next_run = now - relativedelta(days=15)
        self._getExpectedStatements(0)
        self.provider.with_context(step={"hours": 8})._scheduled_pull()
        self._getExpectedStatements(1)

    def test_pull_skip_duplicates_by_unique_import_id(self):
        self.provider.statement_creation_mode = "weekly"
        # Get for two weeks of data.
        self.provider.with_context(
            step={"hours": 8},
            override_date_since=self.now - relativedelta(weeks=2),
            override_date_until=self.now,
        )._pull(
            self.now - relativedelta(weeks=2),
            self.now,
        )
        expected_count = 14 * (24 / 8)
        self._getExpectedLines(expected_count)
        # Get two weeks, but one overlapping with previous.
        self.provider.with_context(
            step={"hours": 8},
            override_date_since=self.now - relativedelta(weeks=3),
            override_date_until=self.now - relativedelta(weeks=1),
        )._pull(
            self.now - relativedelta(weeks=3),
            self.now - relativedelta(weeks=1),
        )
        expected_count = 21 * (24 / 8)
        self._getExpectedLines(expected_count)
        # Get another day, but within statements already retrieved.
        self.provider.with_context(
            step={"hours": 8},
            override_date_since=self.now - relativedelta(weeks=1),
            override_date_until=self.now,
        )._pull(
            self.now - relativedelta(weeks=1),
            self.now,
        )
        self._getExpectedLines(expected_count)

    def test_interval_type_minutes(self):
        self.provider.interval_type = "minutes"
        self.provider._compute_update_schedule()

    def test_interval_type_hours(self):
        self.provider.interval_type = "hours"
        self.provider._compute_update_schedule()

    def test_interval_type_days(self):
        self.provider.interval_type = "days"
        self.provider._compute_update_schedule()

    def test_interval_type_weeks(self):
        self.provider.interval_type = "weeks"
        self.provider._compute_update_schedule()

    def test_pull_no_crash(self):
        self.provider.statement_creation_mode = "weekly"
        with mute_logger(
            "odoo.addons.account_statement_import_online.models"
            ".online_bank_statement_provider"
        ):
            self.provider.with_context(crash=True, scheduled=True)._pull(
                self.now - relativedelta(hours=1),
                self.now,
            )
        self._getExpectedStatements(0)

    def test_pull_scheduled_failed(self):
        """A failed period of a scheduled pull is pulled again by the next one"""
        self.provider.write(
            {
                "interval_type": "days",
                "next_run": fields.Datetime.to_datetime("2021-08-13"),
                "last_successful_run": fields.Datetime.to_datetime(
                    "2021-08-10 12:00:00"
                ),
            }
        )
        with (
            mock.patch(mock_obtain_statement_data) as mock_data,
            mute_logger(
                "odoo.addons.account_statement_import_online.models"
                ".online_bank_statement_provider"
            ),
        ):
            mock_data.side_effect = [
                self._get_statement_line_data(date(2021, 8, 10)),
                Exception("Expected"),
            ]
            self.provider.with_context(scheduled=True)._pull(
                self.provider.last_successful_run, self.provider.next_run
            )
        self.assertEqual(mock_data.call_count, 2)
        self._getExpectedStatements(1)
        self.assertEqual(
            self.provider.last_successful_run, fields.Datetime.to_datetime("2021-08-11")
        )
        self.assertEqual(
            self.provider.next_run, fields.Datetime.to_datetime("2021-08-14")
        )

    def test_pull_scheduled_failed_first_period(self):
        """A failure in the first period keeps the last successful run"""
        self.provider.write(
            {
                "interval_type": "days",
                "next_run": fields.Datetime.to_datetime("2021-08-13"),
                "last_successful_run": fields.Datetime.to_datetime(
                    "2021-08-10 12:00:00"
                ),
            }
        )
        with mute_logger(
            "odoo.addons.account_statement_import_online.models"
            ".online_bank_statement_provider"
        ):
            self.provider.with_context(crash=True, scheduled=True)._pull(
                self.provider.last_successful_run, self.provider.next_run
            )
        self._getExpectedStatements(0)
        self.assertEqual(
            self.provider.last_successful_run,
            fields.Datetime.to_datetime("2021-08-10 12:00:00"),
        )
        self.assertEqual(
            self.provider.next_run, fields.Datetime.to_datetime("2021-08-14")
        )

    def test_pull_crash(self):
        self.provider.statement_creation_mode = "weekly"
        with self.assertRaisesRegex(Exception, "Expected"):
            self.provider.with_context(crash=True)._pull(
                self.now - relativedelta(hours=1),
                self.now,
            )

    def test_pull_httperror(self):
        self.provider.statement_creation_mode = "weekly"
        with self.assertRaises(HTTPError):
            self.provider.with_context(
                crash=True,
                exception=HTTPError(None, 500, "Error", None, None),
            )._pull(
                self.now - relativedelta(hours=1),
                self.now,
            )

    def test_pull_no_balance(self):
        self.provider.with_context(
            step={"hours": 2},
            balance_start=0,
            amount=100.0,
            balance=False,
        )._pull(
            self.now - relativedelta(days=1),
            self.now,
        )
        statements = self._getExpectedStatements(2)
        self.assertFalse(statements[0].balance_start)
        self.assertTrue(statements[0].balance_end)
        self.assertTrue(statements[1].balance_start)

    @freeze_time("2026-08-29 12:00:00")
    def test_pull_no_balance_end_real_follows_lines(self):
        """Without a provider balance, the declared close must follow the lines."""
        self.provider.statement_creation_mode = "monthly"
        provider_context = {
            "step": {"hours": 24},
            "override_date_since": fields.Datetime.to_datetime("2020-01-01"),
            "amount": 1.0,
            "balance_start": 0,
            "balance": False,
        }
        self.provider.with_context(
            **provider_context,
            override_date_until=fields.Datetime.to_datetime("2020-01-31"),
        )._pull(
            fields.Datetime.to_datetime("2020-01-01"),
            fields.Datetime.to_datetime("2020-01-31"),
        )
        statements = self._getExpectedStatements(1)
        self.assertEqual(statements[0].balance_end_real, 30.0)

        # A line lands in a window already written.
        self.provider.with_context(
            **provider_context,
            override_date_until=fields.Datetime.to_datetime("2020-02-15"),
        )._pull(
            fields.Datetime.to_datetime("2020-01-01"),
            fields.Datetime.to_datetime("2020-02-29"),
        )
        statements = self._getExpectedStatements(2)
        self.assertEqual(statements[0].balance_end_real, 31.0)
        self.assertEqual(
            statements[0].balance_end_real,
            statements[0].balance_start + sum(statements[0].line_ids.mapped("amount")),
        )
        # The next window must open on the corrected figure.
        self.assertEqual(statements[1].balance_start, 31.0)

    def _pull_days(self, since, until, hours=24):
        since = fields.Datetime.to_datetime(since)
        until = fields.Datetime.to_datetime(until)
        self.provider.with_context(
            step={"hours": hours},
            override_date_since=since,
            override_date_until=until,
            amount=1.0,
            balance=False,
        )._pull(since, until)

    def test_pull_late_line_rechains_later_statements(self):
        """A line added to an old statement moves every later one."""
        self._pull_days("2020-01-01", "2020-01-04")
        statements = self._getExpectedStatements(3)
        self.assertEqual(statements.mapped("balance_start"), [0.0, 1.0, 2.0])

        # Only the first day is pulled again, now with a second line.
        self._pull_days("2020-01-01", "2020-01-02", hours=12)
        self.assertEqual(statements.mapped("balance_start"), [0.0, 2.0, 3.0])
        self.assertEqual(statements.mapped("balance_end_real"), [2.0, 3.0, 4.0])
        self.assertFalse(any(statements.mapped("problem_description")))

    def test_pull_new_statement_between_rechains_later_statements(self):
        """A statement created before an existing one moves it."""
        self._pull_days("2020-01-01", "2020-01-02")
        self._pull_days("2020-01-03", "2020-01-04")
        self._pull_days("2020-01-02", "2020-01-03")
        statements = self._getExpectedStatements(3)
        self.assertEqual(statements.mapped("balance_start"), [0.0, 1.0, 2.0])
        self.assertFalse(any(statements.mapped("problem_description")))

    def test_pull_late_line_keeps_manual_balance(self):
        """A balance entered by hand is not overwritten, nor are those after it."""
        self._pull_days("2020-01-01", "2020-01-04")
        statements = self._getExpectedStatements(3)
        statements[1].balance_end_real = 50.0
        self._pull_days("2020-01-01", "2020-01-02", hours=12)
        self.assertEqual(statements.mapped("balance_start"), [0.0, 1.0, 2.0])
        self.assertEqual(statements[1].balance_end_real, 50.0)

    def test_pull_late_line_keeps_manual_balance_same_statement(self):
        """A balance entered by hand is kept on the statement that gets the line."""
        self._pull_days("2020-01-01", "2020-01-04")
        statements = self._getExpectedStatements(3)
        statements[0].balance_end_real = 50.0
        self._pull_days("2020-01-01", "2020-01-02", hours=12)
        self.assertEqual(statements[0].balance_end_real, 50.0)
        self.assertEqual(statements.mapped("balance_start"), [0.0, 1.0, 2.0])

        statements[1].balance_end_real = 60.0
        self._pull_days("2020-01-02", "2020-01-03", hours=12)
        self.assertEqual(statements[1].balance_end_real, 60.0)

    @freeze_time("2026-08-29 12:00:00")
    def test_wizard(self):
        now = fields.Datetime.now()
        vals = {
            "date_since": now - relativedelta(hours=1),
            "date_until": now,
        }
        wizard = self.OnlineBankStatementPullWizard.with_context(
            active_model=self.provider._name, active_id=self.provider.id
        ).create(vals)
        wizard.action_pull()
        self._getExpectedStatements(1)

    @freeze_time("2026-08-29 12:00:00")
    def test_wizard_on_journal(self):
        now = fields.Datetime.now()
        vals = {
            "date_since": now - relativedelta(hours=1),
            "date_until": now,
        }
        wizard = self.OnlineBankStatementPullWizard.with_context(
            active_model=self.journal._name, active_id=self.journal.id
        ).create(vals)
        wizard.action_pull()
        self._getExpectedStatements(1)

    def test_pull_statement_partially(self):
        self.provider.statement_creation_mode = "monthly"
        provider_context = {
            "step": {"hours": 24},
            "override_date_since": fields.Datetime.to_datetime("2020-01-01"),
            "amount": 1.0,
            "balance_start": 0,
        }
        # Should create statement for first 30 days of january.
        self.provider.with_context(
            **provider_context,
            override_date_until=fields.Datetime.to_datetime("2020-01-31"),
        )._pull(
            fields.Datetime.to_datetime("2020-01-01"),
            fields.Datetime.to_datetime("2020-01-31"),
        )
        statements = self._getExpectedStatements(1)
        self.assertEqual(statements[0].balance_start, 0.0)
        self.assertEqual(statements[0].balance_end_real, 30.0)
        # Should create statement for first 14 days of february,
        # and add one line to statement for january.
        self.provider.with_context(
            **provider_context,
            override_date_until=fields.Datetime.to_datetime("2020-02-15"),
        )._pull(
            fields.Datetime.to_datetime("2020-01-01"),
            fields.Datetime.to_datetime("2020-02-29"),
        )
        statements = self._getExpectedStatements(2)
        self.assertEqual(statements[0].balance_start, 0.0)
        self.assertEqual(statements[0].balance_end_real, 31.0)
        self.assertEqual(statements[1].balance_start, 31.0)
        self.assertEqual(statements[1].balance_end_real, 45.0)
        # Getting data for rest of februari should not create new statement.
        self.provider.with_context(
            **provider_context,
            override_date_until=fields.Datetime.to_datetime("2020-02-29"),
        )._pull(
            fields.Datetime.to_datetime("2020-01-01"),
            fields.Datetime.to_datetime("2020-02-29"),
        )
        statements = self._getExpectedStatements(2)
        self.assertEqual(statements[0].balance_start, 0.0)
        self.assertEqual(statements[0].balance_end_real, 31.0)
        self.assertEqual(statements[1].balance_start, 31.0)
        self.assertEqual(statements[1].balance_end_real, 59.0)

    def test_tz_utc(self):
        self.provider.tz = "UTC"
        self.provider.with_context(
            step={"hours": 1},
            override_date_since=fields.Datetime.to_datetime("2020-04-17 22:00:00"),
            override_date_until=fields.Datetime.to_datetime("2020-04-18 02:00:00"),
            tz="UTC",
        )._pull(
            fields.Datetime.to_datetime("2020-04-17 22:00:00"),
            fields.Datetime.to_datetime("2020-04-18 02:00:00"),
        )
        statements = self._getExpectedStatements(2)
        lines = statements.mapped("line_ids").sorted(key=lambda r: r.id)
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0].date, date(2020, 4, 17))
        self.assertEqual(lines[1].date, date(2020, 4, 17))
        self.assertEqual(lines[2].date, date(2020, 4, 18))
        self.assertEqual(lines[3].date, date(2020, 4, 18))

    def test_tz_non_utc(self):
        """Test situation where the provider is west of Greenwich.

        In this case, when it is 22:00 according to the provider, it is
        00:00 the next day according to GMT/UTZ.
        """
        self.provider.tz = "Etc/GMT-2"
        self.provider.with_context(
            step={"hours": 1},
            override_date_since=fields.Datetime.to_datetime("2020-04-17 22:00:00"),
            override_date_until=fields.Datetime.to_datetime("2020-04-18 02:00:00"),
            tz="UTC",
        )._pull(
            fields.Datetime.to_datetime("2020-04-17 22:00:00"),
            fields.Datetime.to_datetime("2020-04-18 02:00:00"),
        )
        # The whole pull is the 18th for the provider: a single statement
        statements = self._getExpectedStatements(1)
        self.assertEqual(statements.name, "BANK/2020-04-18")
        lines = statements.mapped("line_ids").sorted(key=lambda r: r.id)
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0].date, date(2020, 4, 18))
        self.assertEqual(lines[1].date, date(2020, 4, 18))
        self.assertEqual(lines[2].date, date(2020, 4, 18))
        self.assertEqual(lines[3].date, date(2020, 4, 18))

    def test_tz_statement_periods(self):
        """The statement periods start at midnight in the timezone of the
        provider, also across daylight saving time changes"""
        self.provider.tz = "Europe/Berlin"
        with mock.patch(mock_obtain_statement_data, return_value=([], {})) as obtain:
            # 1st of October 00:00 until the 2nd of October 00:00 in Berlin
            self.provider._pull(
                fields.Datetime.to_datetime("2026-09-30 22:00:00"),
                fields.Datetime.to_datetime("2026-10-01 22:00:00"),
            )
        obtain.assert_called_once_with(
            fields.Datetime.to_datetime("2026-09-30 22:00:00"),
            fields.Datetime.to_datetime("2026-10-01 22:00:00"),
        )
        self.provider.statement_creation_mode = "monthly"
        with mock.patch(mock_obtain_statement_data, return_value=([], {})) as obtain:
            self.provider._pull(
                fields.Datetime.to_datetime("2026-10-15 12:00:00"),
                fields.Datetime.to_datetime("2026-11-15 12:00:00"),
            )
        # Berlin switches from CEST (UTC+2) to CET (UTC+1) on the 25th of October
        self.assertEqual(
            [call.args for call in obtain.call_args_list],
            [
                (
                    fields.Datetime.to_datetime("2026-09-30 22:00:00"),
                    fields.Datetime.to_datetime("2026-10-31 23:00:00"),
                ),
                (
                    fields.Datetime.to_datetime("2026-10-31 23:00:00"),
                    fields.Datetime.to_datetime("2026-11-30 23:00:00"),
                ),
            ],
        )

    def test_tz_statement_name(self):
        self.provider.tz = "Europe/Berlin"
        self.provider.with_context(
            step={"hours": 1},
            override_date_since=fields.Datetime.to_datetime("2026-09-30 22:30:00"),
            override_date_until=fields.Datetime.to_datetime("2026-09-30 23:30:00"),
        )._pull(
            fields.Datetime.to_datetime("2026-09-30 22:00:00"),
            fields.Datetime.to_datetime("2026-10-01 22:00:00"),
        )
        statement = self._getExpectedStatements(1)
        self.assertEqual(statement.name, "BANK/2026-10-01")
        self.assertEqual(statement.line_ids.date, date(2026, 10, 1))

    def test_other_tz_to_utc(self):
        """Test the situation where we are tot the west of the provider.

        Provider will be GMT/UTC, we will be two hours to the west.
        When we pull data from 22:00 on the 17th of april, for
        the provider this will be from 00:00 on the 18th.

        We will translate the provider times back to our time.
        """
        self.provider.with_context(
            step={"hours": 1},
            tz="Etc/GMT-2",
            override_date_since=fields.Datetime.to_datetime("2020-04-18 00:00:00"),
            override_date_until=fields.Datetime.to_datetime("2020-04-18 04:00:00"),
        )._pull(
            fields.Datetime.to_datetime("2020-04-17 22:00:00"),
            fields.Datetime.to_datetime("2020-04-18 02:00:00"),
        )
        statements = self._getExpectedStatements(2)
        lines = statements.mapped("line_ids").sorted(key=lambda r: r.id)
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0].date, date(2020, 4, 17))
        self.assertEqual(lines[1].date, date(2020, 4, 17))
        self.assertEqual(lines[2].date, date(2020, 4, 18))
        self.assertEqual(lines[3].date, date(2020, 4, 18))

    def test_timestamp_date_only_date(self):
        self.provider.with_context(step={"hours": 1}, timestamp_mode="date")._pull(
            fields.Datetime.to_datetime("2020-04-18 00:00:00"),
            fields.Datetime.to_datetime("2020-04-18 04:00:00"),
        )
        statements = self._getExpectedStatements(1)
        lines = statements.line_ids
        self.assertEqual(len(lines), 24)
        for line in lines:
            self.assertEqual(line.date, date(2020, 4, 18))

    def test_timestamp_date_only_str(self):
        self.provider.with_context(
            step={"hours": 1},
            override_date_since=fields.Datetime.to_datetime("2020-04-18 00:00:00"),
            override_date_until=fields.Datetime.to_datetime("2020-04-18 04:00:00"),
            timestamp_mode="str",
        )._pull(
            fields.Datetime.to_datetime("2020-04-18 00:00:00"),
            fields.Datetime.to_datetime("2020-04-18 04:00:00"),
        )
        statements = self._getExpectedStatements(1)
        lines = statements.line_ids
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0].date, date(2020, 4, 18))
        self.assertEqual(lines[1].date, date(2020, 4, 18))
        self.assertEqual(lines[2].date, date(2020, 4, 18))
        self.assertEqual(lines[3].date, date(2020, 4, 18))

    def test_wizard_debug_no_data(self):
        wizard = self.OnlineBankStatementPullWizard.with_context(
            active_model=self.provider._name,
            active_id=self.provider.id,
        ).create(
            {
                "date_since": self.now - relativedelta(hours=1),
                "date_until": self.now,
            }
        )
        with mock.patch(mock_obtain_statement_data, return_value=None) as mock_data:
            action = wizard.action_debug()
        mock_data.assert_called_once()
        debug_wizard = self.env[action["res_model"]].browse(action["res_id"])
        self.assertEqual(debug_wizard.data, "[]")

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

    def test_dont_create_empty_statements(self):
        """Test the default behavior of not creating empty bank
        statements ('Allow empty statements' field is uncheck at the
        provider level.).
        """
        with mock.patch(mock_obtain_statement_data) as mock_data:
            mock_data.side_effect = [
                self._get_statement_line_data(date(2021, 8, 10)),
                ([], {}),  # August 8th, doesn't have statement
                ([], {}),  # August 9th, doesn't have statement
                self._get_statement_line_data(date(2021, 8, 13)),
            ]
            self.provider._pull(
                fields.Datetime.to_datetime("2021-08-10"),
                fields.Datetime.to_datetime("2021-08-14"),
            )
        statements = self._getExpectedStatements(2)
        self.assertEqual(statements[0].balance_start, 0)
        self.assertEqual(statements[0].balance_end, 100)
        self.assertEqual(len(statements[0].line_ids), 1)
        self.assertEqual(statements[1].balance_start, 100)
        self.assertEqual(statements[1].balance_end, 200)
        self.assertEqual(len(statements[1].line_ids), 1)

    def test_dont_create_statement(self):
        self.provider.statement_creation_mode = "monthly"
        self.provider.create_statement = False
        date_since = fields.Datetime.to_datetime("2024-12-01")
        date_until = fields.Datetime.to_datetime("2024-12-31 23:59:59")
        self.provider.with_context(step={"days": 1})._pull(date_since, date_until)
        self._getExpectedStatements(0)
        self._getExpectedLines(31)

    @mute_logger("odoo.models.unlink")
    def test_unlink_provider(self):
        """Unlink provider should clear fields on journal."""
        self.provider.unlink()
        self.assertEqual(self.journal.bank_statements_source, "undefined")
        self.assertEqual(self.journal.online_bank_statement_provider, False)
        self.assertEqual(self.journal.online_bank_statement_provider_id.id, False)

    def test_neutralize(self):
        """Neutralizing the database deactivates the providers."""
        self.assertTrue(self.provider.active)
        for query in neutralize.get_neutralization_queries(
            ["account_statement_import_online"]
        ):
            self.env.cr.execute(query)
        self.provider.invalidate_recordset(["active"])
        self.assertFalse(self.provider.active)

    def _getExpectedStatements(self, expected_length):
        """Check for length of statement recordset, with helpfull logging."""
        statements = self.AccountBankStatement.search(
            [("journal_id", "=", self.journal.id)], order="date asc"
        )
        actual_length = len(statements)
        # If length not expected, log information about statements.
        if actual_length != expected_length:
            if actual_length == 0:
                _logger.warning(
                    self.env._("No statements found in journal"),
                )
            else:
                _logger.warning(
                    self.env._(
                        "Names and dates for statements found: %s",
                        ", ".join(f"{stmt.name} - {stmt.date}" for stmt in statements),
                    )
                )

        # Now do the normal assert.
        self.assertEqual(len(statements), expected_length)
        # If we got expected number, return them.
        return statements

    def _getExpectedLines(self, expected_length):
        """Check number of lines created."""
        lines = self.AccountBankStatementLine.search(
            [("journal_id", "=", self.journal.id)]
        )
        self.assertEqual(len(lines), expected_length)
        # If we got expected number, return them.
        return lines
