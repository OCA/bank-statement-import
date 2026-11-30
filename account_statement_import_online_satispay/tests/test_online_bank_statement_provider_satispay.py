# Copyright 2026 Luca Orioli <lucaorioli@gmail.com>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import hashlib
import json
from datetime import datetime
from unittest.mock import MagicMock, patch

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from odoo.exceptions import UserError

from odoo.addons.base.tests.common import BaseCommon

MODULE = (
    "odoo.addons.account_statement_import_online_satispay.models."
    "online_bank_statement_provider_satispay"
)
PROVIDER = f"{MODULE}.OnlineBankStatementProviderSatispay"


def satispay_payment(payment_id, insert_date, **values):
    payment = {
        "id": payment_id,
        "type": "TO_BUSINESS",
        "status": "ACCEPTED",
        "expired": False,
        "currency": "EUR",
        "metadata": {},
        "amount_unit": 1250,
        "insert_date": insert_date,
        "expire_date": insert_date,
        "sender": {
            "id": "consumer-1",
            "type": "CONSUMER",
            "name": "Mario Rossi",
            "profile_pictures": {"data": [{"url": "https://example.com/a.jpg"}]},
        },
        "receiver": {"id": "shop-1", "type": "SHOP"},
        "daily_closure": {"id": "20261122", "date": "2026-11-22T00:00:00.000Z"},
    }
    payment.update(values)
    return payment


def response(status=200, content=None):
    mock = MagicMock(ok=status < 400, status_code=status, text=json.dumps(content))
    mock.json.return_value = content
    return mock


class TestOnlineBankStatementProviderSatispay(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.pem = cls.private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
        cls.eur = cls.env.ref("base.EUR")
        cls.eur.active = True
        cls.journal = cls.env["account.journal"].create(
            {
                "name": "Satispay",
                "type": "bank",
                "code": "SATIS",
                "currency_id": cls.eur.id,
                "bank_statements_source": "online",
            }
        )
        cls.provider = cls.env["online.bank.statement.provider"].create(
            {
                "name": "Satispay",
                "service": "satispay",
                "journal_id": cls.journal.id,
                "username": "KEY-ID",
                "certificate_private_key": cls.pem,
                "tz": "UTC",
            }
        )

    def _mock_pages(self, *pages):
        calls = []
        answers = list(pages)

        def request(method, path, payload=None, sign=True):
            calls.append(path)
            payments = answers.pop(0)
            return {"has_more": bool(answers), "data": payments}

        return patch(f"{PROVIDER}._satispay_request", side_effect=request), calls

    def test_payments_of_the_period(self):
        mock, calls = self._mock_pages(
            [
                satispay_payment("P4", "2026-11-22T21:05:00.000Z"),
                satispay_payment("P3", "2026-11-22T17:55:12.743Z"),
            ],
            [
                satispay_payment("P2", "2026-11-22T00:00:00.000Z"),
                # Before the period, the search stop here
                satispay_payment("P1", "2026-11-21T23:59:59.000Z"),
                satispay_payment("P0", "2026-11-21T10:00:00.000Z"),
            ],
        )
        with mock:
            lines, values = self.provider._obtain_statement_data(
                datetime(2026, 11, 22), datetime(2026, 11, 23)
            )
        self.assertEqual(values, {})
        self.assertEqual([line["ref"] for line in lines], ["P4", "P3", "P2"])
        self.assertEqual(len(calls), 2)
        self.assertIn("starting_after_timestamp=1795392000000", calls[0])
        self.assertIn("status=ACCEPTED", calls[0])
        self.assertIn("starting_after=P3", calls[1])
        line = lines[1]
        self.assertEqual(line["date"], datetime(2026, 11, 22, 17, 55, 12, 743000))
        self.assertEqual(line["amount"], 12.5)
        self.assertEqual(line["payment_ref"], "Satispay payment: Mario Rossi")
        self.assertEqual(line["partner_name"], "Mario Rossi")
        self.assertEqual(line["transaction_type"], "TO_BUSINESS")
        self.assertEqual(line["unique_import_id"], "P3")
        raw = json.loads(line["raw_data"])
        self.assertEqual(raw["daily_closure"]["id"], "20261122")
        self.assertNotIn("profile_pictures", raw["sender"])

    def test_refunds_and_other_payments(self):
        mock, calls = self._mock_pages(
            [
                satispay_payment(
                    "R1",
                    "2026-11-22T12:00:00.000Z",
                    type="REFUND_TO_BUSINESS",
                    amount_unit=500,
                    sender={"id": "shop-1", "type": "SHOP"},
                    receiver={"id": "consumer-1", "type": "CONSUMER"},
                ),
                satispay_payment("X1", "2026-11-22T11:00:00.000Z", status="CANCELED"),
                satispay_payment("X2", "2026-11-22T10:00:00.000Z", currency="CHF"),
                satispay_payment("P1", "2026-11-22T09:00:00.000Z", sender={}),
            ],
        )
        with mock:
            lines = self.provider._obtain_statement_data(
                datetime(2026, 11, 22), datetime(2026, 11, 23)
            )[0]
        self.assertEqual([line["ref"] for line in lines], ["R1", "P1"])
        self.assertEqual(lines[0]["amount"], -5.0)
        self.assertEqual(lines[0]["payment_ref"], "Satispay refund")
        self.assertFalse(lines[0]["partner_name"])
        self.assertEqual(lines[1]["payment_ref"], "Satispay payment")

    def test_pull_creates_lines(self):
        mock = self._mock_pages([satispay_payment("P1", "2026-11-22T17:55:12.743Z")])[0]
        with mock:
            self.provider._pull(datetime(2026, 11, 22), datetime(2026, 11, 23))
        line = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.journal.id)]
        )
        self.assertEqual(line.amount, 12.5)
        self.assertEqual(line.partner_name, "Mario Rossi")
        # The framework prefix the id with the journal
        self.assertTrue(line.unique_import_id.endswith("-P1"))
        mock = self._mock_pages([satispay_payment("P1", "2026-11-22T17:55:12.743Z")])[0]
        with mock:
            self.provider._pull(datetime(2026, 11, 22), datetime(2026, 11, 23))
        self.assertEqual(
            self.env["account.bank.statement.line"].search_count(
                [("journal_id", "=", self.journal.id)]
            ),
            1,
        )

    def test_signature(self):
        path = "/g_business/v1/payments?status=ACCEPTED&limit=100"
        with patch(f"{MODULE}.requests.request") as request:
            request.return_value = response(content={"has_more": False, "data": []})
            self.provider._satispay_request("GET", path)
        url = request.call_args.args[1]
        headers = request.call_args.kwargs["headers"]
        self.assertEqual(url, "https://authservices.satispay.com" + path)
        digest = "SHA-256=" + base64.b64encode(hashlib.sha256(b"").digest()).decode()
        self.assertEqual(headers["Digest"], digest)
        self.assertEqual(headers["Host"], "authservices.satispay.com")
        authorization = headers["Authorization"]
        self.assertTrue(authorization.startswith('Signature keyId="KEY-ID"'))
        signature = authorization.split('signature="')[1].rstrip('"')
        message = (
            f"(request-target): get {path}\n"
            "host: authservices.satispay.com\n"
            f"date: {headers['Date']}\n"
            f"digest: {digest}"
        )
        self.private_key.public_key().verify(
            base64.b64decode(signature),
            message.encode(),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )

    def test_api_base(self):
        self.provider.api_base = "https://staging.authservices.satispay.com/"
        headers = self.provider._satispay_signature_headers("GET", "/path", b"")
        self.assertEqual(headers["Host"], "staging.authservices.satispay.com")

    def test_invalid_private_key(self):
        self.provider.certificate_private_key = "not a key"
        with self.assertRaises(UserError):
            self.provider._satispay_signature_headers("GET", "/path", b"")

    def test_private_key_not_shown(self):
        self.assertFalse(self.provider.satispay_private_key)
        self.assertTrue(self.provider.satispay_private_key_set)
        # An empty field keep the saved key
        self.provider.satispay_private_key = False
        self.assertEqual(self.provider.certificate_private_key, self.pem)
        self.provider.satispay_private_key = "NEW KEY"
        self.assertEqual(self.provider.certificate_private_key, "NEW KEY")

    def test_errors(self):
        with patch(f"{MODULE}.requests.request") as request:
            request.return_value = response(403, {"message": "Invalid signature"})
            with self.assertRaisesRegex(UserError, "403 Invalid signature"):
                self.provider._satispay_request("GET", "/path")
            request.side_effect = requests.ConnectionError("down")
            with self.assertRaisesRegex(UserError, "down"):
                self.provider._satispay_request("GET", "/path")

    def test_generate_keys(self):
        with self.assertRaises(UserError):
            self.provider.action_satispay_generate_keys()
        self.provider.satispay_activation_code = "ACTIVATION"
        with (
            patch(f"{MODULE}.SATISPAY_KEY_SIZE", 2048),
            patch(f"{MODULE}.requests.request") as request,
        ):
            request.return_value = response(content={"key_id": "NEW-KEY-ID"})
            self.provider.action_satispay_generate_keys()
        url = request.call_args.args[1]
        self.assertTrue(url.endswith("/g_business/v1/authentication_keys"))
        self.assertNotIn("Authorization", request.call_args.kwargs["headers"])
        payload = json.loads(request.call_args.kwargs["data"])
        self.assertEqual(payload["token"], "ACTIVATION")
        self.assertEqual(payload["public_key"], self.provider.certificate_public_key)
        self.assertEqual(self.provider.username, "NEW-KEY-ID")
        self.assertFalse(self.provider.satispay_activation_code)
        private_key = serialization.load_pem_private_key(
            self.provider.certificate_private_key.encode(), password=None
        )
        self.assertEqual(
            private_key.public_key()
            .public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode(),
            payload["public_key"],
        )
        self.provider.satispay_activation_code = "ACTIVATION"
        with (
            patch(f"{MODULE}.SATISPAY_KEY_SIZE", 2048),
            patch(f"{MODULE}.requests.request") as request,
        ):
            request.return_value = response(content={})
            with self.assertRaises(UserError):
                self.provider.action_satispay_generate_keys()
        self.assertEqual(self.provider.username, "NEW-KEY-ID")
