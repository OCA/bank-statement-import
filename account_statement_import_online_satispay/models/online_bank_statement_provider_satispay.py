# Copyright 2026 Luca Orioli <lucaorioli@gmail.com>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import base64
import hashlib
import json
from datetime import datetime
from email.utils import formatdate
from urllib.parse import urlencode, urlparse

import pytz
import requests
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from odoo import api, fields, models
from odoo.exceptions import UserError

SATISPAY_API_BASE = "https://authservices.satispay.com"
SATISPAY_PAYMENTS_PATH = "/g_business/v1/payments"
SATISPAY_KEYS_PATH = "/g_business/v1/authentication_keys"
SATISPAY_PAGE_SIZE = 100
SATISPAY_TIMEOUT = 60
SATISPAY_KEY_SIZE = 4096
SATISPAY_ACCEPTED = "ACCEPTED"
SATISPAY_REFUND = "REFUND_TO_BUSINESS"


class OnlineBankStatementProviderSatispay(models.Model):
    _inherit = "online.bank.statement.provider"

    satispay_activation_code = fields.Char(
        help="The activation code of the shop, generated in the Satispay "
        "Dashboard. It can be used only once: generating the keys consumes it.",
    )
    satispay_private_key = fields.Text(
        compute="_compute_satispay_private_key",
        inverse="_inverse_satispay_private_key",
        groups="base.group_system",
        help="The private key, in PEM format, whose public key is registered in "
        "Satispay. It is filled in by the key generation; once saved it is not "
        "shown again: paste a new key to replace it.",
    )
    satispay_private_key_set = fields.Boolean(
        compute="_compute_satispay_private_key",
        groups="base.group_system",
    )

    @api.depends("certificate_private_key")
    def _compute_satispay_private_key(self):
        for provider in self:
            provider.satispay_private_key = False
            provider.satispay_private_key_set = bool(provider.certificate_private_key)

    def _inverse_satispay_private_key(self):
        for provider in self:
            if provider.satispay_private_key:
                provider.certificate_private_key = provider.satispay_private_key

    @api.model
    def _get_available_services(self):
        return super()._get_available_services() + [
            ("satispay", "Satispay"),
        ]

    def action_satispay_generate_keys(self):
        self.ensure_one()
        if not self.satispay_activation_code:
            raise UserError(self.env._("Enter the Satispay activation code first."))
        private_key = rsa.generate_private_key(
            public_exponent=65537, key_size=SATISPAY_KEY_SIZE
        )
        public_pem = (
            private_key.public_key()
            .public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode()
        )
        content = self._satispay_request(
            "POST",
            SATISPAY_KEYS_PATH,
            {"public_key": public_pem, "token": self.satispay_activation_code},
            sign=False,
        )
        if not content.get("key_id"):
            raise UserError(self.env._("Satispay did not return a key id."))
        self.write(
            {
                "username": content["key_id"],
                "certificate_private_key": private_key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                ).decode(),
                "certificate_public_key": public_pem,
                "satispay_activation_code": False,
            }
        )

    def _obtain_statement_data(self, date_since, date_until):
        self.ensure_one()
        if self.service != "satispay":
            return super()._obtain_statement_data(
                date_since,
                date_until,
            )  # pragma: no cover
        date_since = _satispay_naive_utc(date_since)
        date_until = _satispay_naive_utc(date_until)
        currency = (self.currency_id or self.company_id.currency_id).name
        lines = []
        for payment in self._satispay_get_payments(date_since, date_until):
            if self._satispay_is_importable(payment, currency):
                lines.append(self._satispay_payment_to_line(payment))
        return lines, {}

    def _satispay_is_importable(self, payment, currency):
        return (
            payment.get("status") == SATISPAY_ACCEPTED
            and payment.get("currency", currency) == currency
        )

    def _satispay_payment_to_line(self, payment):
        sign = -1 if payment.get("type") == SATISPAY_REFUND else 1
        # The sender of a refund is the shop
        sender = payment.get("sender") or {}
        name = sender.get("name") if sign > 0 else False
        if sign > 0:
            label = self.env._("Satispay payment")
        else:
            label = self.env._("Satispay refund")
        # Temporary links, they expires
        raw_payment = dict(payment, sender=dict(sender))
        raw_payment["sender"].pop("profile_pictures", None)
        return {
            "date": _satispay_parse_date(payment["insert_date"]),
            "amount": sign * (payment.get("amount_unit") or 0) / 100,
            "payment_ref": f"{label}: {name}" if name else label,
            "ref": payment["id"],
            "partner_name": name or False,
            "transaction_type": payment.get("type") or False,
            "unique_import_id": payment["id"],
            "raw_data": json.dumps(raw_payment),
        }

    def _satispay_get_payments(self, date_since, date_until):
        """Satispay list the payments from the newest one: start at the end
        of the period and stop at the first payment before it's start."""
        params = {
            "status": SATISPAY_ACCEPTED,
            "limit": SATISPAY_PAGE_SIZE,
            "starting_after_timestamp": _satispay_timestamp(date_until),
        }
        while True:
            content = self._satispay_request(
                "GET", f"{SATISPAY_PAYMENTS_PATH}?{urlencode(params)}"
            )
            payments = content.get("data") or []
            for payment in payments:
                if _satispay_parse_date(payment["insert_date"]) < date_since:
                    return
                yield payment
            if not payments or not content.get("has_more"):
                return
            params = {
                "status": SATISPAY_ACCEPTED,
                "limit": SATISPAY_PAGE_SIZE,
                "starting_after": payments[-1]["id"],
            }

    def _satispay_signature_headers(self, method, path, body):
        """See https://developers.satispay.com/reference/create-the-string"""
        host = urlparse(self._satispay_api_base()).hostname
        date = formatdate(usegmt=True)
        digest = "SHA-256=" + base64.b64encode(hashlib.sha256(body).digest()).decode()
        message = (
            f"(request-target): {method.lower()} {path}\n"
            f"host: {host}\n"
            f"date: {date}\n"
            f"digest: {digest}"
        )
        try:
            private_key = serialization.load_pem_private_key(
                (self.certificate_private_key or "").encode(), password=None
            )
        except (ValueError, TypeError, UnsupportedAlgorithm) as error:
            raise UserError(
                self.env._(
                    "The Satispay private key is not a valid PEM key: %(error)s",
                    error=error,
                )
            ) from error
        signature = base64.b64encode(
            private_key.sign(message.encode(), padding.PKCS1v15(), hashes.SHA256())
        ).decode()
        return {
            "Host": host,
            "Date": date,
            "Digest": digest,
            "Authorization": (
                f'Signature keyId="{self.username}", algorithm="rsa-sha256", '
                'headers="(request-target) host date digest", '
                f'signature="{signature}"'
            ),
        }

    def _satispay_api_base(self):
        return (self.api_base or SATISPAY_API_BASE).rstrip("/")

    def _satispay_request(self, method, path, payload=None, sign=True):
        """The path include the query string, which is signed to."""
        body = json.dumps(payload).encode() if payload is not None else b""
        headers = {"Accept": "application/json"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if sign:
            headers.update(self._satispay_signature_headers(method, path, body))
        try:
            response = requests.request(
                method,
                self._satispay_api_base() + path,
                data=body or None,
                headers=headers,
                timeout=SATISPAY_TIMEOUT,
            )
        except requests.RequestException as error:
            raise UserError(
                self.env._(
                    "Satispay API call failed: %(path)s: %(error)s",
                    path=path,
                    error=error,
                )
            ) from error
        try:
            content = response.json()
        except ValueError:
            content = {}
        if not response.ok:
            message = (
                content.get("message") if isinstance(content, dict) else None
            ) or response.text
            raise UserError(
                self.env._(
                    "Satispay API call failed: %(path)s: %(status)s %(message)s",
                    path=path,
                    status=response.status_code,
                    message=message,
                )
            )
        return content if isinstance(content, dict) else {}


def _satispay_naive_utc(date):
    if date.tzinfo:
        date = date.astimezone(pytz.utc).replace(tzinfo=None)
    return date


def _satispay_parse_date(value):
    return _satispay_naive_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))


def _satispay_timestamp(date):
    return int(date.replace(tzinfo=pytz.utc).timestamp() * 1000)
