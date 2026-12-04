# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
import base64

from odoo.tests.common import TransactionCase
from odoo.tools.misc import file_path


class TestClosingBalance(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        eur_currency = cls.env.ref("base.EUR")
        eur_currency.active = True
        bank = cls.env["res.partner.bank"].create(
            {
                "acc_number": "NL77ABNA0574908765",
                "partner_id": cls.env.ref("base.main_partner").id,
                "company_id": cls.env.ref("base.main_company").id,
                "bank_id": cls.env.ref("base.res_bank_1").id,
            }
        )
        cls.journal = cls.env["account.journal"].create(
            {
                "name": "Bank Journal - (test camt closing balance)",
                "code": "TBNKCLB",
                "type": "bank",
                "bank_account_id": bank.id,
                "currency_id": eur_currency.id,
            }
        )

    def _read_sample(self, name):
        path = file_path(f"account_statement_import_camt/tests/samples/{name}")
        with open(path, "rb") as sample:
            return sample.read()

    def _import(self, data):
        result = (
            self.env["account.statement.import"]
            .create(
                {
                    "statement_filename": "test import",
                    "statement_file": base64.b64encode(data),
                }
            )
            ._import_file()
        )
        return self.env["account.bank.statement"].browse(result["statement_ids"])

    def test_camt053_keeps_reported_closing_balance(self):
        statement = self._import(self._read_sample("test-camt053"))
        # The entries of this sample do not add up to its closing balance
        self.assertEqual(statement.balance_start, 15568.27)
        self.assertEqual(statement.balance_end, 15555.28)
        self.assertEqual(statement.balance_end_real, 15121.12)
        self.assertFalse(statement.is_complete)

    def test_camt054_closing_balance_from_entries(self):
        statement = self._import(self._read_sample("test-camt054"))
        self.assertEqual(
            statement.balance_end_real,
            statement.balance_start + sum(statement.line_ids.mapped("amount")),
        )
        self.assertTrue(statement.is_complete)
