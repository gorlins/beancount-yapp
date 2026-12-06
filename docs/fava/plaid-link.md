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

![Naming a newly linked institution](images/plaid-link-save.png)

The suggested profile name comes from the institution's name; an existing
profile is never overwritten. Each linked profile also has:

- **Update**: Link's update mode, to reconnect when a login expires or Plaid
  reports an error such as `ITEM_LOGIN_REQUIRED`.
- **Add or remove accounts**: update mode with account selection.
- **Remove**: removes the Item from Plaid (which stops billing for it) and
  deletes its token, after a confirmation. This can't be undone.

Plaid credentials come from the `fava` process's environment, as for the `yapp`
command (see the [main README](../../README.md#plaid-usage)), or from the
`dotenv` file below. Fava's `--read-only` mode disables everything but the
listing.

Settings go in an optional dict, all keys optional:

```beancount
2026-01-01 custom "fava-extension" "beancount_yapp.fava" "{
  'profiles': ['my-bank'],     # also show these profiles
  'dotenv': '.env',            # credentials file, relative to the ledger
  'keyring_service': 'plaid',  # where access tokens are kept
  'client_name': 'beancount',  # name shown in Plaid Link
  'country_codes': ['US'],
  'language': 'en',
}"
```

The keyring can't list its entries, so yapp keeps an index of profile names
next to the tokens. Tokens stored with an older version aren't in it until they
are stored again; list them under `profiles` to show them anyway.
