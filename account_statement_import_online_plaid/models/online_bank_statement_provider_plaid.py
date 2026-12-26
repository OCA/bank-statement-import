# Copyright 2024 Binhex - Adasat Torres de León.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

AVAILABLE_LANGS = [
    "da",
    "nl",
    "en",
    "et",
    "fr",
    "de",
    "hi",
    "it",
    "lv",
    "lt",
    "no",
    "pl",
    "pt",
    "ro",
    "es",
    "sv",
    "vi",
]


class OnlineBankStatementProvider(models.Model):
    _inherit = "online.bank.statement.provider"
    plaid_access_token = fields.Char()
    plaid_host = fields.Selection(
        [
            ("sandbox", "Sandbox"),
            ("production", "Production"),
        ],
        default="sandbox",
    )
    plaid_account_id = fields.Char(
        string="Plaid Account",
        help="Identifier of the Plaid account this journal imports. A link "
        "with Plaid can cover several accounts of the same bank: left empty, "
        "the transactions of all of them are imported.",
    )

    def _obtain_statement_data(self, date_since, date_until):
        self.ensure_one()
        if self.service != "plaid":
            return super()._obtain_statement_data(date_since, date_until)
        return self._plaid_retrieve_data(date_since, date_until), {}

    @api.model
    def _get_available_services(self):
        return super()._get_available_services() + [
            ("plaid", "Plaid.com"),
        ]

    def _country_code(self):
        if self.journal_id.bank_id and self.journal_id.bank_id.country:
            return self.journal_id.bank_id.country.code
        if self.journal_id.company_id.country_id:
            return self.journal_id.company_id.country_id.code
        raise UserError(_("Country code not found for the bank or the company..."))

    def _verify_lang(self, lang):
        if lang not in AVAILABLE_LANGS:
            return "en"
        return lang

    def action_sync_with_plaid(self):
        self.ensure_one()
        plaid_interface = self.env["plaid.interface"]
        args = [self.username, self.password, self.plaid_host]
        client = plaid_interface._client(*args)
        lang = (
            self.env["res.lang"]._lang_get(self.env.lang or self.env.user.lang).iso_code
        )
        company_name = self.env.company.name

        link_token = plaid_interface._link(
            client=client,
            language=self._verify_lang(lang),
            country_code=self._country_code(),
            company_name=company_name,
            products=["transactions"],
        )
        return {
            "type": "ir.actions.client",
            "tag": "plaid_login",
            "params": {
                "call_model": "online.bank.statement.provider",
                "call_method": "plaid_create_access_token",
                "token": link_token,
                "object_id": self.id,
            },
            "target": "new",
        }

    def _plaid_retrieve_data(self, date_since, date_until):
        if not self.plaid_access_token:
            raise UserError(
                _(
                    "Please link your Plaid account first by "
                    "clicking on 'Sync with Plaid'."
                )
            )
        plaid_interface = self.env["plaid.interface"]
        args = [self.username, self.password, self.plaid_host]
        client = plaid_interface._client(*args)
        transactions = plaid_interface._get_transactions(
            client,
            self.plaid_access_token,
            date_since,
            date_until,
            account_id=self.plaid_account_id or None,
        )
        return self._prepare_vals_for_statement(transactions)

    @api.model
    def plaid_create_access_token(self, public_token, active_id):
        provider = self.browse(active_id)
        plaid_interface = self.env["plaid.interface"]
        client = plaid_interface._client(
            provider.username, provider.password, provider.plaid_host
        )
        args = [client, public_token]
        provider.plaid_access_token = plaid_interface._login(*args)
        if provider.plaid_access_token:
            provider._plaid_keep_single_account()
            return True
        return False

    def _plaid_get_accounts(self):
        self.ensure_one()
        if not self.plaid_access_token:
            raise UserError(
                _(
                    "Please link your Plaid account first by "
                    "clicking on 'Sync with Plaid'."
                )
            )
        plaid_interface = self.env["plaid.interface"]
        client = plaid_interface._client(self.username, self.password, self.plaid_host)
        return plaid_interface._get_accounts(client, self.plaid_access_token)

    def _plaid_keep_single_account(self):
        """Set the account when the link covers only one.

        Otherwise the current value is kept, so that a pull with the account
        of a previous link fails instead of importing all of them.
        """
        self.ensure_one()
        try:
            accounts = self._plaid_get_accounts()
        except ValidationError:
            return
        if len(accounts) == 1:
            self.plaid_account_id = accounts[0]["account_id"]

    def action_select_plaid_account(self):
        self.ensure_one()
        lines = self.env["plaid.account.select.line"].create(
            [
                {
                    "provider_id": self.id,
                    "plaid_account_id": account["account_id"],
                    "name": account["name"],
                    "mask": account["mask"],
                    "account_type": account["type"],
                    "subtype": account["subtype"],
                }
                for account in self._plaid_get_accounts()
            ]
        )
        return {
            "type": "ir.actions.act_window",
            "name": _("Select the Plaid Account"),
            "res_model": lines._name,
            "view_mode": "list",
            "domain": [("id", "in", lines.ids)],
            "target": "new",
        }

    def _prepare_vals_for_statement(self, transactions):
        return [
            {
                "date": transaction["date"],
                "ref": transaction["name"],
                "payment_ref": transaction["name"],
                "unique_import_id": transaction["transaction_id"],
                "amount": float(transaction["amount"]) * -1.00,
                "raw_data": transaction,
            }
            for transaction in transactions
        ]
