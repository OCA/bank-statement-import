1. Open a journal's online bank statement provider and select **Connect / Renew**.
2. Select the institution, complete consent in the bank and return to Odoo in
   the same browser session. The journal's IBAN must match a unique authorized
   bank account.
3. If another journal uses the same application, country and customer type,
   select **Reuse Existing Session** after configuring its own IBAN. It will
   only link an account present in a current session. A new authorization can
   always be created instead.
4. Use **Pull Online Bank Statement** and **Import Transactions** to download
   a period. The **Show Transaction Data** button is a preview and creates no
   accounting records. If Create Statement is off, check the journal's bank
   transactions instead of the statement list.
5. Configure the normal OCA scheduled pull. The connector posts an expiration
   reminder in the provider chatter seven days before consent expires.
6. **Disconnect** detaches the current journal. If no other journal uses the
   session, it also revokes the remote authorization. To stop all access,
   disconnect every associated journal, use Revoke on the application session
   (accounting managers), or revoke consent at Enable Banking.
   Renewing one journal preserves other journals using its prior session.

Only BOOK transactions are imported.
