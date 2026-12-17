Once configured, statement lines are created automatically in the linked journal.
Each line carries:

- **Date** — `postedAt` timestamp (falls back to `createdAt` for pending transactions)
- **Amount** — negative for debits, positive for credits
- **Reference** — bank description, external memo, and note concatenated with ` | `
- **Partner name** — counterparty name from Mercury
- **Account number** — counterparty account number (used for ACH partner matching)

Transactions are deduplicated by Mercury's transaction UUID, so pulling the same
date range twice will not create duplicate statement lines.

Only pending and sent transactions are imported; failed, cancelled, blocked and
reversed ones are not.

With **Include Pending Transactions** enabled, a pending transaction can still fail or
post for a different amount. Every pull looks up each line imported while pending in
the last 90 days and follows what Mercury did:

- **Failed, cancelled or blocked** — the line is deleted, and its statement too if it
  is left empty. A bounced check deposit is the usual case. When the company keeps an
  audit trail, the journal entry is cancelled instead of deleted.
- **Sent** — the line is marked settled, and its amount corrected if Mercury posted a
  different one. Date and label stay as imported.
- **Reversed** — left for review.
- **Any other status** — re-checked on the next pull.

The declared balances of the changed statement and the later ones are re-chained so
they stay valid, as far as they only mirror their lines.

A line is left in place, with a message on its journal entry and on the provider, when
it is reconciled in whole or in part, when its statement balance was entered by hand,
or when Odoo refuses the change (a lock date, for instance). It is then no longer
re-checked. A failed lookup is logged and retried on the next pull.
