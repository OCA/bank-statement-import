## Enable Banking

1. Sign in to the [Enable Banking control panel](https://enablebanking.com/cp/applications).
2. Register an API application. Use **Sandbox** for synthetic bank data. Use
   **Production** for real accounts. Restricted production activation permits
   only accounts explicitly linked through **Activate by linking accounts**.
   For full commercial use, contact Enable Banking for activation and pricing.
3. Go to Accounting > Configuration > Enable Banking Applications in Odoo.
   Create an application for the company and copy the displayed Redirect URL
   into the Enable Banking registration. The URL must match exactly, including
   its scheme, host, port and path. In production, use HTTPS.
4. Save the Application ID and download the RSA private key (PEM). Paste the
   complete PEM in the Odoo application, including its initial and final lines.
5. For production, provide a valid data protection email and your organization's
   published privacy and terms URLs in the Enable Banking control panel.
   These can be on any company website or published directly in Odoo using
   the optional legal pages described below. Review the documents before
   publication. The URLs are not required for sandbox applications.

## Odoo journals

Create a bank journal with the account's exact IBAN, currency.
Select Online (OCA), then Enable Banking. Open the provider,
select the company application, bank country, customer type and bank timezone.

## Optional legal pages

Open Settings > Users & Companies > Companies and select the legal entity.
In Enable Banking Legal Pages, prepare drafts, complete all required legal
sections, add a monitored data protection contact, and review both documents.
The administrator can publish both pages or withdraw them together. Edits to
published text take effect on save.

Copy the displayed privacy and terms URLs into the Enable Banking control panel.
Check them in a private browser window. Production applications need publicly
accessible HTTPS pages. The short routes refer to the main company; company
specific routes end in the company's numeric ID. Unpublished pages return 404.

The supplied templates are starting points only. Have the responsible
organization review the legal content and its actual processing arrangements
before publishing. Do not put bank account details or secrets in public text.

See [Enable Banking API documentation](https://enablebanking.com/docs/api/) and
[account linking](https://enablebanking.com/docs/api/linked-accounts/).

## Reproducible sandbox test

1. Register a Sandbox application at
   [API Applications](https://enablebanking.com/cp/applications).
   Set the redirect URL to the exact URL displayed by the Odoo application.
   For local HTTP, the example is `http://127.0.0.1:8069/enable_banking/response`.
3. Open [Mock ASPSP](https://enablebanking.com/cp/mock-aspsp) and import
   `tests/mock_aspsp.json`. This is synthetic EUR data with 12 booked
   transactions on 2026-12-10, including a named closing balance.
4. Set up a dedicated journal using IBAN `ES9121000418450200051332`.
   Choose Online (OCA), Enable Banking, country Spain, Personal, timezone
   Europe/Madrid, daily statement interval and Create Statement.
5. Set the journal's application and complete Connect / Renew for Mock ASPSP.
   No bank credentials are required by the mock institution.
