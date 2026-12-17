# Copyright 2019 ForgeFlow, S.L.
# Copyright 2020 CorporateHub (https://corporatehub.eu)
# Copyright 2025 Jacques-Etienne Baudoux (BCIM) <je@bcim.be>
# Copyright 2025 Simone Rubino
# Copyright 2026 Michael Tietz (MT Software) <mtietz@mt-software.de>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import itertools
import logging
import math
import re
import warnings
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from io import BytesIO, StringIO
from os import path

import openpyxl

from odoo import api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

try:
    from csv import reader

    import xlrd
    from xlrd.xldate import xldate_as_datetime
except (OSError, ImportError) as err:  # pragma: no cover
    _logger.error(err)

try:
    import chardet
except ImportError:
    _logger.warning(
        "chardet library not found, please install it "
        "from http://pypi.python.org/pypi/chardet"
    )


class AccountStatementImportSheetParser(models.TransientModel):
    _name = "account.statement.import.sheet.parser"
    _description = "Bank Statement Import Sheet Parser"

    @api.model
    def parse_header(self, csv_or_xlsx, mapping):
        if mapping.no_header:
            return []
        header_line = mapping.header_lines_skip_count
        # prevent negative indexes
        if header_line > 0:
            header_line -= 1
        if isinstance(csv_or_xlsx, tuple):
            # Check if it's xlrd or openpyxl
            if hasattr(csv_or_xlsx[1], "row_values"):
                # xlrd workbook
                header = [
                    str(value).strip()
                    for value in csv_or_xlsx[1].row_values(header_line)
                ]
            else:
                # openpyxl workbook
                sheet = csv_or_xlsx[1]
                header_row = list(
                    sheet.iter_rows(min_row=header_line + 1, max_row=header_line + 1)
                )[0]
                header = [
                    str(cell.value).strip() if cell.value is not None else ""
                    for cell in header_row
                ]
        else:
            [next(csv_or_xlsx) for _i in range(header_line)]
            header = [value.strip() for value in next(csv_or_xlsx)]
        if mapping.offset_column:
            header = header[mapping.offset_column :]
        return header

    @api.model
    def parse(self, data_file, mapping, filename):
        journal = self.env["account.journal"].browse(self.env.context.get("journal_id"))
        currency_code = (journal.currency_id or journal.company_id.currency_id).name
        account_number = journal.bank_account_id.acc_number

        lines = self._parse_lines(mapping, data_file, currency_code)
        if not lines:
            return currency_code, account_number, [{"transactions": []}]

        lines = list(sorted(lines, key=lambda line: line["timestamp"]))
        first_line = lines[0]
        last_line = lines[-1]
        data = {
            "date": first_line["timestamp"].date(),
            "name": self.env._(
                "%(code)s: %(filename)s",
                code=journal.code,
                filename=path.basename(filename),
            ),
        }

        if mapping.balance_column:
            balance_start = first_line["balance"]
            balance_start -= first_line["amount"]
            balance_end = last_line["balance"]
            data.update(
                {
                    "balance_start": balance_start,
                    "balance_end_real": balance_end,
                }
            )
        transactions = list(
            itertools.chain.from_iterable(
                map(lambda line: self._convert_line_to_transactions(line), lines)
            )
        )
        data.update({"transactions": transactions})

        return currency_code, account_number, [data]

    def _get_column_indexes(self, header, column_name, mapping):
        column_indexes = []
        if (
            mapping[column_name]
            and isinstance(mapping[column_name], Iterable)
            and "," in mapping[column_name]
        ):
            # We have to concatenate the values
            column_names_or_indexes = mapping[column_name].split(",")
        else:
            column_names_or_indexes = [mapping[column_name]]
        for column_name_or_index in column_names_or_indexes:
            if not column_name_or_index:
                continue
            column_index = None
            if mapping.no_header:
                try:
                    column_index = int(column_name_or_index)
                # pylint: disable=except-pass
                except Exception:
                    pass
                if column_index is not None:
                    column_indexes.append(column_index)
            else:
                if column_name_or_index:
                    column_indexes.append(header.index(column_name_or_index))
        return column_indexes

    def _get_column_names(self):
        return [
            "timestamp_column",
            "currency_column",
            "amount_column",
            "amount_debit_column",
            "amount_credit_column",
            "balance_column",
            "original_currency_column",
            "original_amount_column",
            "debit_credit_column",
            "transaction_id_column",
            "description_column",
            "notes_column",
            "reference_column",
            "partner_name_column",
            "bank_name_column",
            "bank_account_column",
        ]

    def _get_csv_options(self, mapping):
        csv_options = {}
        csv_delimiter = mapping._get_column_delimiter_character()
        if csv_delimiter:
            csv_options["delimiter"] = csv_delimiter
        if mapping.quotechar:
            csv_options["quotechar"] = mapping.quotechar
        return csv_options

    def _get_data_parsers(self):
        """List of callables that can parse a file.

        They accept `mapping` and `data_file` arguments and return the parsed file.
        """
        return [
            self._parse_data_xlsx,
            self._parse_data_xlrd,
            self._parse_data_csv,
        ]

    def _parse_data_xlrd(self, mapping, data_file):
        try:
            workbook = xlrd.open_workbook(
                file_contents=data_file,
                encoding_override=(
                    mapping.file_encoding if mapping.file_encoding else None
                ),
            )
            csv_or_xlsx = (
                workbook,
                workbook.sheet_by_index(0),
            )
        except xlrd.XLRDError:
            _logger.debug("Failed decoding with xlrd", exc_info=True)
            csv_or_xlsx = None
        return csv_or_xlsx

    def _parse_data_xlsx(self, mapping, data_file):
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings(
                    "ignore",
                    category=UserWarning,
                    message=".*Workbook contains no default style.*",
                )
                workbook = openpyxl.load_workbook(
                    filename=BytesIO(data_file),
                    read_only=True,
                    data_only=True,
                )
        except Exception:
            _logger.debug("Failed decoding with openpyxl", exc_info=True)
            return None
        return (workbook, workbook.active)

    def _decode_data_file(self, data_file, encoding="utf-8"):
        """Decode `data_file` with `encoding`."""
        try:
            decoded_file = data_file.decode(encoding)
        except UnicodeDecodeError:
            # Try auto guessing the format
            detected_encoding = chardet.detect(data_file).get("encoding", False)
            if not detected_encoding:
                _logger.debug("Failed decoding detection")
            decoded_file = data_file.decode(detected_encoding)
        return decoded_file

    def _parse_data_csv(self, mapping, data_file):
        csv_options = self._get_csv_options(mapping)
        decoded_file = self._decode_data_file(data_file, encoding=mapping.file_encoding)
        if decoded_file:
            parsed_data = reader(StringIO(decoded_file), **csv_options)
        else:
            parsed_data = None
        return parsed_data

    def _parse_data(self, mapping, data_file):
        """Try the available parsers for `data_file`.

        The available parsers are returned by `_get_data_parsers`.
        """

        for parser in self._get_data_parsers():
            if parsed_data := parser(mapping, data_file):
                break
        else:
            raise UserError(self.env._("Failed to parse file"))
        return parsed_data

    def _parse_lines(self, mapping, data_file, currency_code):
        parsed_data = self._parse_data(mapping, data_file)
        columns = dict()
        header = self.parse_header(parsed_data, mapping)

        # NOTE no seria necesario debit_column y credit_column ya que tenemos los
        # respectivos campos related
        for column_name in self._get_column_names():
            columns[column_name] = self._get_column_indexes(
                header, column_name, mapping
            )
        data = parsed_data, data_file
        return self._parse_rows(mapping, currency_code, data, columns)

    def _get_values_from_column(self, values, columns, column_name):
        indexes = columns[column_name]
        content_l = []
        max_index = len(values) - 1
        for index in indexes:
            if isinstance(index, int):
                if index <= max_index:
                    content_l.append(values[index])
            else:
                if index in values:
                    content_l.append(values[index])
        if all(isinstance(content, str) for content in content_l):
            return " ".join(content_l)
        elif any(isinstance(content, int) for content in content_l):
            # Convert all content to string and join when we have integers
            return " ".join(str(content) for content in content_l)
        else:
            # Fallback to first content for other mixed types
            return content_l[0]

    def _parse_rows(self, mapping, currency_code, data, columns):  # noqa: C901
        csv_or_xlsx, data_file = data

        # Get the numbers of rows of the file
        if isinstance(csv_or_xlsx, tuple):
            sheet = csv_or_xlsx[1]
            # Check if it's xlrd or openpyxl
            if hasattr(sheet, "nrows"):
                # xlrd
                numrows = sheet.nrows
            else:
                # openpyxl
                numrows = sheet.max_row
        else:
            numrows = len(str(data_file.strip()).split("\\n"))

        label_line = mapping.header_lines_skip_count
        footer_line = numrows - mapping.footer_lines_skip_count

        if isinstance(csv_or_xlsx, tuple):
            rows = range(label_line, footer_line)
        else:
            rows = csv_or_xlsx

        lines = []
        for index, row in enumerate(rows, label_line):
            if isinstance(csv_or_xlsx, tuple):
                book = csv_or_xlsx[0]
                sheet = csv_or_xlsx[1]
                values = []
                # Check if it's xlrd or openpyxl
                if hasattr(sheet, "row_len"):
                    # xlrd
                    for col_index in range(mapping.offset_column, sheet.row_len(row)):
                        cell_type = sheet.cell_type(row, col_index)
                        cell_value = sheet.cell_value(row, col_index)
                        if cell_type == xlrd.XL_CELL_DATE:
                            cell_value = xldate_as_datetime(cell_value, book.datemode)
                        values.append(cell_value)
                else:
                    # openpyxl
                    row_data = list(sheet.iter_rows(min_row=row + 1, max_row=row + 1))[
                        0
                    ]
                    for col_index, cell in enumerate(row_data):
                        if col_index < mapping.offset_column:
                            continue
                        values.append(cell.value)
            else:
                if index >= footer_line:
                    continue
                values = list(row)
            # Some banks pad the values to a fixed width
            values = [
                value.strip() if isinstance(value, str) else value for value in values
            ]
            if mapping.skip_empty_lines and not any(values):
                continue

            timestamp = self._get_values_from_column(
                values, columns, "timestamp_column"
            )
            currency = (
                self._get_values_from_column(values, columns, "currency_column")
                if columns["currency_column"]
                else currency_code
            )

            def _decimal(column_name, values):
                if columns[column_name]:
                    return self._parse_decimal(
                        self._get_values_from_column(values, columns, column_name),
                        mapping,
                    )

            if mapping.amount_type == "distinct_credit_debit":
                amount = abs(_decimal("amount_debit_column", values) or 0)
                if not amount:
                    amount = -abs(_decimal("amount_credit_column", values) or 0)
            elif mapping.amount_type == "simple_value":
                amount = _decimal("amount_column", values)
            elif mapping.amount_type == "absolute_value":
                amount = abs(_decimal("debit_credit_column", values) or 0)

            balance = (
                self._get_values_from_column(values, columns, "balance_column")
                if columns["balance_column"]
                else None
            )
            original_currency = (
                self._get_values_from_column(
                    values, columns, "original_currency_column"
                )
                if columns["original_currency_column"]
                else None
            )
            original_amount = (
                self._get_values_from_column(values, columns, "original_amount_column")
                if columns["original_amount_column"]
                else None
            )
            debit_credit = (
                self._get_values_from_column(values, columns, "debit_credit_column")
                if columns["debit_credit_column"]
                else None
            )
            transaction_id = (
                self._get_values_from_column(values, columns, "transaction_id_column")
                if columns["transaction_id_column"]
                else None
            )
            description = (
                self._get_values_from_column(values, columns, "description_column")
                if columns["description_column"]
                else None
            )
            notes = (
                self._get_values_from_column(values, columns, "notes_column")
                if columns["notes_column"]
                else None
            )
            reference = (
                self._get_values_from_column(values, columns, "reference_column")
                if columns["reference_column"]
                else None
            )
            partner_name = (
                self._get_values_from_column(values, columns, "partner_name_column")
                if columns["partner_name_column"]
                else None
            )
            bank_name = (
                self._get_values_from_column(values, columns, "bank_name_column")
                if columns["bank_name_column"]
                else None
            )
            bank_account = (
                self._get_values_from_column(values, columns, "bank_account_column")
                if columns["bank_account_column"]
                else None
            )

            debit_column = (
                self._get_values_from_column(values, columns, "amount_debit_column")
                if columns["amount_debit_column"]
                else None
            )

            credit_column = (
                self._get_values_from_column(values, columns, "amount_credit_column")
                if columns["amount_credit_column"]
                else None
            )

            if currency != currency_code:
                continue

            if isinstance(timestamp, str):
                timestamp = datetime.strptime(timestamp, mapping.timestamp_format)
                if timestamp.year == 1900:
                    # No year indicated, so put the current or previous one depending
                    # on the current month (i.e. in January, importing December)
                    now = datetime.now()
                    year = now.year
                    if timestamp.month > now.month:
                        year -= 1
                    timestamp = timestamp.replace(year=year)

            if balance is not None:
                balance = self._parse_decimal(balance, mapping)

            if debit_credit is not None:
                amount = abs(amount)
                if debit_credit == mapping.debit_value:
                    amount = -amount

            if debit_column and credit_column:
                debit_amount = self._parse_decimal(debit_column, mapping)
                debit_amount = abs(debit_amount)
                credit_amount = self._parse_decimal(credit_column, mapping)
                credit_amount = abs(credit_amount)
                amount = -(credit_amount - debit_amount)

            if original_amount:
                original_amount = math.copysign(
                    self._parse_decimal(original_amount, mapping), amount
                )
            else:
                original_amount = 0.0
            if mapping.amount_inverse_sign:
                amount = -amount
                original_amount = -original_amount
                balance = -balance if balance is not None else balance
            line = {
                "timestamp": timestamp,
                "amount": amount,
                "currency": currency,
                "original_amount": original_amount,
                "original_currency": original_currency,
            }
            if balance is not None:
                line["balance"] = balance
            if transaction_id is not None:
                line["transaction_id"] = transaction_id
            if description is not None:
                line["description"] = description
            if notes is not None:
                line["notes"] = notes
            if reference is not None:
                line["reference"] = reference
            if partner_name is not None:
                line["partner_name"] = partner_name
            if bank_name is not None:
                line["bank_name"] = bank_name
            if bank_account is not None:
                line["bank_account"] = bank_account

            if line:
                lines.append(line)
        return lines

    @api.model
    def _convert_line_to_transactions(self, line):  # noqa: C901
        """Hook for extension"""
        timestamp = line["timestamp"]
        amount = line["amount"]
        currency = line["currency"]
        original_amount = line["original_amount"]
        original_currency = line["original_currency"]
        transaction_id = line.get("transaction_id")
        description = line.get("description")
        notes = line.get("notes")
        reference = line.get("reference")
        partner_name = line.get("partner_name")
        bank_name = line.get("bank_name")
        bank_account = line.get("bank_account")

        transaction = {
            "date": timestamp,
            "amount": str(amount),
        }

        if original_currency == currency:
            original_currency = None
            if not amount:
                amount = original_amount
            original_amount = "0.0"

        if original_currency:
            original_currency = self.env["res.currency"].search(
                [("name", "=", original_currency)],
                limit=1,
            )
            if original_currency:
                transaction["foreign_currency_id"] = original_currency.id
            if original_amount:
                transaction["amount_currency"] = str(original_amount)

        if currency:
            currency = self.env["res.currency"].search(
                [("name", "=", currency)],
                limit=1,
            )
            if currency:
                transaction["currency_id"] = currency.id

        if transaction_id:
            transaction["unique_import_id"] = (
                f"{transaction_id}-{int(timestamp.timestamp())}"
            )

        transaction["payment_ref"] = description or self.env._("N/A")
        if reference:
            transaction["ref"] = reference

        note = ""
        if bank_name:
            note += self.env._("Bank: %s; ") % (bank_name,)
        if bank_account:
            note += self.env._("Account: %s; ") % (bank_account,)
        if transaction_id:
            note += self.env._("Transaction ID: %s; ") % (transaction_id,)
        if note and notes:
            note = f"{notes}\n{note.strip()}"
        elif note:
            note = note.strip()
        elif notes:
            note = notes
        if note:
            transaction["narration"] = note

        if partner_name:
            transaction["partner_name"] = partner_name
        if bank_account:
            transaction["account_number"] = bank_account

        return [transaction]

    @api.model
    def _parse_decimal(self, value, mapping):
        if isinstance(value, Decimal):
            return float(value)
        elif isinstance(value, float):
            return value
        thousands, decimal = mapping._get_float_separators()
        # Remove all characters except digits, thousands separator,
        # decimal separator, and signs
        value = (
            re.sub(
                r"[^\d\-+" + re.escape(thousands) + re.escape(decimal) + "]+",
                "",
                str(value),
            )
            or "0"
        )
        # Values without digits (e.g. "-", used in some exports to indicate an empty
        # amount) are not valid numbers: treat them as zero.
        if not re.search(r"\d", value):
            value = "0"
        value = value.replace(thousands, "")
        float_separator = "."
        if decimal:
            value = value.replace(decimal, float_separator)
        else:
            journal = self.env["account.journal"].browse(
                self.env.context.get("journal_id")
            )
            currency = journal.currency_id or journal.company_id.currency_id
            decimal_places = currency.decimal_places if currency else 2
            value = value[:-decimal_places] + float_separator + value[-decimal_places:]
        return float(value)
