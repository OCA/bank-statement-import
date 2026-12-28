This module imports the payments received by a [Satispay](https://www.satispay.com)
shop as bank statement lines, through the Satispay GBusiness API.

Each accepted payment becomes a line with:

- "Satispay payment" and the name of the payer, when Satispay gives it, as
  label, and the name of the payer as counterpart name;
- the Satispay payment id as reference, and the type of the payment as
  transaction type;
- the payment, as returned by Satispay, in the raw data.

Refunds to the customers are imported as negative lines.

Satispay keys are per shop: a provider imports the payments of one shop.
Satispay gives neither the balance of the shop nor its fees, so the statements
have no starting and ending balance. Satispay transfers the payments of each
day to the bank account of the shop, net of its fees: the transfer is
reconciled with the account of the Satispay journal, with the fee as
difference.
