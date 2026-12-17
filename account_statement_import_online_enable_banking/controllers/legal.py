# Copyright 2026 Bernat Obrador(APSL-Nagarro)<bernat.obrador@nagarro.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import http
from odoo.http import request


class EnableBankingLegalController(http.Controller):
    @http.route(
        ["/enable_banking/privacy", "/enable_banking/privacy/<int:company_id>"],
        type="http",
        auth="public",
        methods=["GET"],
        sitemap=False,
    )
    def privacy(self, company_id=None, **kwargs):
        return self._document(company_id, "privacy")

    @http.route(
        ["/enable_banking/terms", "/enable_banking/terms/<int:company_id>"],
        type="http",
        auth="public",
        methods=["GET"],
        sitemap=False,
    )
    def terms(self, company_id=None, **kwargs):
        return self._document(company_id, "terms")

    def _document(self, company_id, kind):
        # The short URLs always refer to the main company, regardless of cookies.
        if company_id is None:
            company_id = request.env.ref("base.main_company").id
        if not isinstance(company_id, int):
            raise request.not_found()
        company = (
            request.env["res.company"]
            .sudo()
            .search([("id", "=", company_id), ("eb_publish", "=", True)], limit=1)
        )
        if not company:
            raise request.not_found()
        titles = {
            "privacy": request.env._("Privacy notice"),
            "terms": request.env._("Terms of use"),
        }
        other = "terms" if kind == "privacy" else "privacy"
        return request.render(
            "account_statement_import_online_enable_banking.public_document",
            {
                "company_name": company.name,
                "title": titles[kind],
                "body_text": company.eb_privacy
                if kind == "privacy"
                else company.eb_terms,
                "contact": company.eb_public_email,
                "other_path": f"/enable_banking/{other}/{company.id}",
                "other_title": titles[other],
            },
            headers={"Cache-Control": "no-store"},
        )
