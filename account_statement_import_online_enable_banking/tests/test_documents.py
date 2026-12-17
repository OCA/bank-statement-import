# Copyright 2026 Bernat Obrador(APSL-Nagarro)<bernat.obrador@nagarro.com>
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install")
class TestDocuments(HttpCase):
    def test_public_documents(self):
        company = self.env.ref("base.main_company")
        company.eb_publish = False
        path = "/enable_banking/privacy"
        self.assertEqual(self.url_open(path).status_code, 404)
        with self.assertRaises(ValidationError):
            company.write({"eb_public_email": False, "eb_publish": True})
        company.write(
            {
                "eb_privacy": "Alpha <script>test()</script>",
                "eb_terms": "Conditions Beta",
                "eb_public_email": "privacy@example.org",
                "eb_publish": True,
            }
        )
        page = self.url_open(path)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Alpha &lt;script&gt;", page.text)
        self.assertNotIn("Conditions Beta", page.text)
        self.assertIn(
            "Conditions Beta", self.url_open(f"/enable_banking/terms/{company.id}").text
        )
        other = self.env["res.company"].create(
            {
                "name": "Other EB",
                "eb_privacy": "Other text",
                "eb_terms": "Other terms",
                "eb_public_email": "contact@example.org",
                "eb_publish": True,
            }
        )
        response = self.url_open(f"{path}/{other.id}")
        self.assertIn("Other text", response.text)
        self.assertNotIn("Alpha", response.text)
        other.eb_publish = False
        self.assertEqual(self.url_open(f"{path}/{other.id}").status_code, 404)

    def test_prepare_draft(self):
        company = self.env.company
        company.write(
            {"eb_publish": False, "eb_privacy": "Reviewed", "eb_terms": False}
        )
        company.action_eb_draft()
        self.assertEqual(company.eb_privacy, "Reviewed")
        self.assertIn("[Complete", company.eb_terms)
        with self.assertRaises(ValidationError):
            company.write(
                {"eb_publish": True, "eb_public_email": "privacy@example.org"}
            )
        self.assertTrue(
            company.eb_terms_url.endswith(f"/enable_banking/terms/{company.id}")
        )
