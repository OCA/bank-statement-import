Satispay signs every request with a private key whose public key is registered
in Satispay. The module generates the key pair and registers it.

1. In the [Satispay Dashboard](https://dashboard.satispay.com), open the shop
   and generate an activation code for the API, as described in the
   [Satispay API documentation](https://developers.satispay.com/docs/credentials).

2. Ensure your user has the necessary permissions. Assign the user to the
   group "Technical / Show Full Accounting Features".

3. Go to "Invoicing" -> "Configuration" -> "Online Bank Statement
   Providers", create a provider with the service "Satispay" on the journal of
   the shop, enter the activation code and click "Generate Keys". The module
   saves the key id and the private key; the activation code can be used only
   once.

If you already have a key id and its private key, enter them instead of the
activation code.

To test with a Satispay sandbox account, ask Satispay for a sandbox activation
code, activate the developer mode and set
`https://staging.authservices.satispay.com` as API base before generating the
keys.
