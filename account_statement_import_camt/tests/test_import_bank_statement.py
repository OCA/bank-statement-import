# Copyright 2013-2016 Therp BV <https://therp.nl>
# Copyright 2017 Open Net Sàrl
# Copyright 2020 Camptocamp
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
import base64
import difflib
import pprint
import tempfile
from datetime import date
from pathlib import Path

from odoo.tests.common import TransactionCase
from odoo.tools.misc import file_path


class TestParserCommon(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.parser = cls.env["account.statement.import.camt.parser"]

    def _do_parse_test(self, inputfile, goldenfile, max_diff_count=None):
        """Imports ``inputfile`` and confronts its output against ``goldenfile`` data

        An AssertionError is raised if max_diff_count < 0

        :param inputfile: file to import and test
        :type inputfile: Path or str
        :param goldenfile: file to use for comparison (the expected values)
        :type goldenfile: Path or str
        :param max_diff_count: maximum nr of lines that can differ (default: 2)
        :type max_diff_count: int
        """
        max_diff_count = max_diff_count or 2
        assert max_diff_count >= 0
        diff = self._get_files_diffs(*map(self._to_filepath, (inputfile, goldenfile)))
        self.assertLessEqual(
            len(diff),
            max_diff_count,
            f"Actual output doesn't match expected output:\n{''.join(diff)}",
        )

    def _get_files_diffs(self, inputfile_path, goldenfile_path) -> list:
        """Creates diffs between ``inputfile_path`` and ``goldenfile_path`` data

        :param inputfile_path: path for file to import and test
        :type inputfile_path: Path
        :param goldenfile_path: path for file to use for comparison
                                (the expected values)
        :type goldenfile_path: Path
        """

        # Read the input file, store the actual imported values
        with open(file_path(inputfile_path), "rb") as inputf:
            res = self.parser.parse(inputf.read())
        # Read the output file, store the expected imported values
        with open(file_path(goldenfile_path)) as goldf:
            gold_name, gold_lines = goldf.name, goldf.readlines()
        # Save the imported values in a tmp file to compare them w/ the expected values
        with tempfile.NamedTemporaryFile(mode="w+", suffix=".pydata") as tempf:
            pprint.pprint(res, tempf, width=160)
            tempf.seek(0)
            out_name, out_lines = tempf.name, tempf.readlines()
        # Return a list of diffs
        return list(difflib.unified_diff(gold_lines, out_lines, gold_name, out_name))

    def _to_filepath(self, file):
        """Converts ``obj`` to a ``pathlib.Path`` object

        For backward compatibility: allows ``obj`` to be just a string representing only
        a filename, and this method will convert it to filepath for files inside the
        ``test_files`` folder (this behavior was previously hardcoded in method
        ``TestParser._do_parse_test()``)

        :param obj: the object to convert
        :type obj: Path or str
        """
        if isinstance(file, str) and len(Path(file).parts) == 1:
            file = Path("account_statement_import_camt") / "tests/samples" / file
        return Path(file)


class TestParser(TestParserCommon):
    """Tests for the camt parser itself."""

    def test_parse(self):
        self._do_parse_test("test-camt053", "golden-camt053.pydata")

    def test_parse_camt054(self):
        self._do_parse_test("test-camt054", "golden-camt054.pydata")

    def test_parse_txdtls(self):
        self._do_parse_test("test-camt053-txdtls", "golden-camt053-txdtls.pydata")

    def test_parse_no_ntry(self):
        self._do_parse_test("test-camt053-no-ntry", "golden-camt053-no-ntry.pydata")

    def _parse_remittance(self, remittance):
        """Parse a statement with one transaction that has the given RmtInf"""
        return self._parse_batch(remittance)[0]

    def _parse_batch(self, *remittances):
        """Parse a statement with one entry that has a transaction per RmtInf"""
        details = "".join(
            f"""
                      <TxDtls>
                        <Refs><InstrId>INSTRUCTION</InstrId></Refs>
                        <RmtInf>{remittance}</RmtInf>
                      </TxDtls>
            """
            for remittance in remittances
        )
        statement = f"""
            <Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08">
              <BkToCstmrStmt>
                <GrpHdr><MsgId>TEST</MsgId></GrpHdr>
                <Stmt>
                  <Id>TEST</Id>
                  <Ntry>
                    <Amt Ccy="EUR">300.00</Amt>
                    <CdtDbtInd>CRDT</CdtDbtInd>
                    <BookgDt><Dt>2026-02-01</Dt></BookgDt>
                    <NtryDtls>{details}</NtryDtls>
                  </Ntry>
                </Stmt>
              </BkToCstmrStmt>
            </Document>
        """
        _currency, _account, statements = self.parser.parse(statement.encode())
        return statements[0]["transactions"]

    def test_parse_referred_documents(self):
        """The number and amount of each settled invoice are kept"""
        transaction = self._parse_remittance(
            """
            <Strd>
              <RfrdDocInf><Nb>INV/2026/00002</Nb></RfrdDocInf>
              <RfrdDocAmt><RmtdAmt Ccy="EUR">100.00</RmtdAmt></RfrdDocAmt>
            </Strd>
            <Strd>
              <RfrdDocInf><Nb>INV/2026/00003</Nb></RfrdDocInf>
              <RfrdDocAmt>
                <DuePyblAmt Ccy="EUR">250.50</DuePyblAmt>
                <RmtdAmt Ccy="EUR">220.00</RmtdAmt>
              </RfrdDocAmt>
            </Strd>
            <Strd>
              <RfrdDocInf><Nb>RINV/2026/00001</Nb></RfrdDocInf>
              <RfrdDocAmt><CdtNoteAmt Ccy="EUR">20.00</CdtNoteAmt></RfrdDocAmt>
            </Strd>
            """
        )
        self.assertEqual(
            transaction["payment_ref"],
            "INV/2026/00002\nINV/2026/00003\nRINV/2026/00001",
        )
        self.assertIn(
            "Referred Documents (RmtInf/Strd/RfrdDocInf): "
            "INV/2026/00002: 100.00 EUR | INV/2026/00003: 220.00 EUR | "
            "RINV/2026/00001: -20.00 EUR",
            transaction["narration"],
        )

    def test_parse_referred_documents_shared_or_missing_amount(self):
        """An amount is never attributed to a single document by guessing"""
        transaction = self._parse_remittance(
            """
            <Strd>
              <RfrdDocInf><Nb>INV/1</Nb></RfrdDocInf>
              <RfrdDocInf><Nb>INV/2</Nb></RfrdDocInf>
              <RfrdDocAmt><RmtdAmt Ccy="EUR">300.00</RmtdAmt></RfrdDocAmt>
            </Strd>
            <Strd><RfrdDocInf><Nb>INV/3</Nb></RfrdDocInf></Strd>
            """
        )
        self.assertIn("INV/1, INV/2: 300.00 EUR | INV/3", transaction["narration"])

    def test_parse_referred_documents_remitted_and_credit_note_amount(self):
        """The remitted amount is preferred, although it comes last in the schema"""
        transaction = self._parse_remittance(
            """
            <Strd>
              <RfrdDocInf><Nb>INV/1</Nb></RfrdDocInf>
              <RfrdDocAmt>
                <DuePyblAmt Ccy="EUR">250.00</DuePyblAmt>
                <CdtNoteAmt Ccy="EUR">20.00</CdtNoteAmt>
                <RmtdAmt Ccy="EUR">230.00</RmtdAmt>
              </RfrdDocAmt>
            </Strd>
            """
        )
        self.assertIn("INV/1: 230.00 EUR", transaction["narration"])

    def test_parse_referred_documents_batch(self):
        """The documents of a payment are not shown in the next one"""
        first, second = self._parse_batch(
            """
            <Strd>
              <RfrdDocInf><Nb>INV/1</Nb></RfrdDocInf>
              <RfrdDocAmt><RmtdAmt Ccy="EUR">100.00</RmtdAmt></RfrdDocAmt>
            </Strd>
            """,
            "<Strd><CdtrRefInf><Ref>RF18539007547034</Ref></CdtrRefInf></Strd>",
        )
        self.assertIn("INV/1: 100.00 EUR", first["narration"])
        self.assertNotIn("INV/1", second["narration"])

    def test_parse_referred_documents_empty_number(self):
        """A document with an empty number does not block the import"""
        transaction = self._parse_remittance(
            "<Strd><RfrdDocInf><Nb/></RfrdDocInf></Strd>"
        )
        self.assertEqual(transaction["payment_ref"], "INSTRUCTION")
        self.assertNotIn("Referred Documents", transaction["narration"])

    def test_parse_referred_documents_keep_unstructured_label(self):
        """The unstructured text is still preferred as label"""
        transaction = self._parse_remittance(
            """
            <Ustrd>Payment of February</Ustrd>
            <Strd><RfrdDocInf><Nb>INV/2026/00002</Nb></RfrdDocInf></Strd>
            """
        )
        self.assertEqual(transaction["payment_ref"], "Payment of February")
        self.assertIn("INV/2026/00002", transaction["narration"])

    def test_parse_without_referred_documents(self):
        """Other transactions do not change"""
        transaction = self._parse_remittance(
            "<Strd><CdtrRefInf><Ref>RF18539007547034</Ref></CdtrRefInf></Strd>"
        )
        self.assertEqual(transaction["payment_ref"], "INSTRUCTION")
        self.assertNotIn("Referred Documents", transaction["narration"])


class TestImport(TransactionCase):
    """Run test to import camt import."""

    transactions = [
        {
            "account_number": "NL46ABNA0499998748",
            "amount": -754.25,
            "date": date(year=2014, month=1, day=5),
            "ref": "435005714488-ABNO33052620",
        },
        {
            "remote_account": "NL46ABNA0499998748",
            "transferred_amount": -564.05,
            "value_date": date(year=2014, month=1, day=5),
            "ref": "TESTBANK/NL/20141229/01206408",
        },
        {
            "remote_account": "NL46ABNA0499998748",
            "transferred_amount": -100.0,
            "value_date": date(year=2014, month=1, day=5),
            "ref": "TESTBANK/NL/20141229/01206407",
        },
        {
            "remote_account": "NL69ABNA0522123643",
            "transferred_amount": 1405.31,
            "value_date": date(year=2014, month=1, day=5),
            "ref": "115",
        },
    ]

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        eur = cls.env.ref("base.EUR")
        eur.write({"active": True})
        bank = cls.env["res.partner.bank"].create(
            {
                "acc_number": "NL77ABNA0574908765",
                "partner_id": cls.env.ref("base.main_partner").id,
                "company_id": cls.env.ref("base.main_company").id,
                "bank_id": cls.env.ref("base.res_bank_1").id,
            }
        )
        cls.env["res.partner.bank"].create(
            {
                "acc_number": "NL46ABNA0499998748",
                "partner_id": cls.env.ref("base.main_partner").id,
                "company_id": cls.env.ref("base.main_company").id,
                "bank_id": cls.env.ref("base.res_bank_1").id,
            }
        )
        cls.env["account.journal"].create(
            {
                "name": "Bank Journal - (test camt)",
                "code": "TBNKCAMT",
                "type": "bank",
                "bank_account_id": bank.id,
                "currency_id": eur.id,
            }
        )

    def test_statement_import(self):
        """Test correct creation of single statement."""
        testfile = file_path("account_statement_import_camt/tests/samples/test-camt053")
        with open(testfile, "rb") as datafile:
            camt_file = base64.b64encode(datafile.read())

            self.env["account.statement.import"].create(
                {
                    "statement_filename": "test import",
                    "statement_file": camt_file,
                }
            ).import_file_button()

            bank_st_record = self.env["account.bank.statement"].search(
                [("name", "=", "1234Test/1")], limit=1
            )
            statement_lines = bank_st_record.line_ids
            self.assertTrue(
                any(
                    all(
                        line[key] == self.transactions[0][key]
                        for key in ["amount", "date", "ref"]
                    )
                    # TODO and bank_account_id was removed from line
                    # and line.bank_account_id.acc_number
                    # == self.transactions[0]["account_number"]
                    for line in statement_lines
                )
            )

    def test_zip_import(self):
        """Test import of multiple statements from zip file."""
        testfile = file_path(
            "account_statement_import_camt/tests/samples/test-camt053.zip"
        )
        with open(testfile, "rb") as datafile:
            camt_file = base64.b64encode(datafile.read())
            self.env["account.statement.import"].create(
                {"statement_filename": "test import", "statement_file": camt_file}
            ).import_file_button()
            bank_st_record = self.env["account.bank.statement"].search(
                [("name", "in", ["1234Test/2", "1234Test/3"])]
            )

        self.assertTrue(all([st.line_ids for st in bank_st_record]))
        self.assertEqual(bank_st_record[0].line_ids.mapped("sequence"), [1, 2, 3])
