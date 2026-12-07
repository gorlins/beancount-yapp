# Plaid page in Fava

With the `fava` extra (see the [main README](../../README.md#installation)), the
`beancount_yapp.fava` extension adds a **Plaid** page to
[Fava](https://beancount.github.io/fava/):

```beancount
2026-01-01 custom "fava-extension" "beancount_yapp.fava"
```

![Plaid page, listing linked profiles](images/plaid-link.png)

The page lists every linked profile with its institution, accounts (with the
account ids the importers need), balances and connection status. *Link a bank*
and *Link a brokerage* open Plaid Link for a new Item (`transactions` or
`investments`); afterwards you name the profile and Fava exchanges the public
token and stores the access token in the keyring, with no copying.

Expand an account (▸) for every field Plaid's `/accounts/get` reports about
it, such as its official name, all balances (available, current, limit, and
currency), holder category, and persistent account id. *Connection details*
shows the Item from `/item/get` (its products, consent, and any error), its
sync status, and the institution from `/institutions/get_by_id` (its URL,
routing numbers, OAuth support, and health), whose logo also appears next to
the profile name. Balances are the ones Plaid last fetched, not a real-time
`/accounts/balance/get`, which Plaid bills per call. Fields Plaid leaves unset
aren't shown.

![An account and a connection expanded](images/plaid-link-details.png)

![Naming a newly linked institution](images/plaid-link-save.png)

The suggested profile name comes from the institution's name; an existing
profile is never overwritten. Each linked profile also has:

- **Update**: Link's update mode, to reconnect when a login expires or Plaid
  reports an error such as `ITEM_LOGIN_REQUIRED`.
- **Add or remove accounts**: update mode with account selection.
- **Remove**: removes the Item from Plaid (which stops billing for it) and
  deletes its token, after a confirmation. This can't be undone.

Configuration, from Plaid credentials to the keyring service and the name
Plaid Link shows, comes from the `fava` process's environment (or a `.env`
file), exactly as for the `bean-yapp` command; see the
[main README](../../README.md#plaid-usage). Fava's `--read-only` mode disables
everything but the listing.

The keyring can't list its entries, so yapp keeps an index of profile names
next to the tokens. Tokens stored with an older version aren't in it until they
are stored again; to show them anyway, list them in the extension's only setting:

```beancount
2026-01-01 custom "fava-extension" "beancount_yapp.fava" "{'profiles': ['my-bank']}"
```
