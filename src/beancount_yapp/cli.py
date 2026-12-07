"""``bean-yapp`` command line: manage stored tokens and Plaid Items, download
transactions, and print category accounts."""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from collections.abc import Sequence
from getpass import getpass
from typing import Any

from .client import PlaidClient
from .export import KINDS, latest_sync_cursor, to_plain, write_pages
from .taxonomy import TAXONOMY_URL, open_entries, read_taxonomy
from .tokens import TokenNotFoundError


def _cmd_set_token(client: PlaidClient, args: argparse.Namespace) -> int:
    token = args.token or getpass(prompt="Access token: ")
    if not token:
        print("No token given; nothing stored.", file=sys.stderr)
        return 1
    client.tokens.set(args.profile, token)
    print(f"Stored access token for profile {args.profile!r}.")
    return 0


def _cmd_profiles(client: PlaidClient, args: argparse.Namespace) -> int:
    for profile in client.tokens.profiles():
        print(profile)
    return 0


def _cmd_link_token(client: PlaidClient, args: argparse.Namespace) -> int:
    print(client.create_link_token(args.products, update_profile=args.update))
    return 0


def _cmd_exchange(client: PlaidClient, args: argparse.Namespace) -> int:
    client.exchange_public_token(args.profile, args.public_token)
    print(f"Stored access token for profile {args.profile!r}.")
    return 0


def _cmd_accounts(client: PlaidClient, args: argparse.Namespace) -> int:
    response = client.get_accounts(args.profile)
    print(json.dumps(to_plain(response), indent=2))
    return 0


def _select_accounts(
    accounts: list[dict[str, Any]], args: argparse.Namespace
) -> list[dict[str, Any]]:
    if args.account:
        by_id = {a["account_id"]: a for a in accounts}
        missing = [i for i in args.account if i not in by_id]
        if missing:
            raise SystemExit(f"error: unknown account id(s) for {args.profile!r}: {missing}")
        return [by_id[i] for i in args.account]
    # Plaid only has investment transactions for investment accounts, and vice versa.
    want_investment = args.kind == "investments"
    return [a for a in accounts if (a.get("type") == "investment") == want_investment]


def _cmd_download(client: PlaidClient, args: argparse.Namespace) -> int:
    accounts = _select_accounts(to_plain(client.get_accounts(args.profile))["accounts"], args)
    if args.cursor is not None and len(accounts) != 1:
        print("error: --cursor needs exactly one account (use --account)", file=sys.stderr)
        return 1
    end = args.end or datetime.date.today()
    start = args.start or end - datetime.timedelta(days=args.days)
    now = datetime.datetime.now(datetime.UTC)

    for acct in accounts:
        acct_id = acct["account_id"]
        pages: list[Any]
        if args.kind == "sync":
            cursor = (
                args.cursor if args.cursor is not None else latest_sync_cursor(args.output, acct_id)
            )
            pages = client.sync_pages(args.profile, cursor, acct_id)
        elif args.kind == "investments":
            pages = list(
                client.iter_investment_transaction_pages(args.profile, start, end, [acct_id])
            )
        else:
            pages = list(client.iter_transaction_pages(args.profile, start, end, [acct_id]))
        for path in write_pages(pages, args.output, acct, args.kind, response_time=now):
            print(path)
    return 0


def _cmd_remove(client: PlaidClient, args: argparse.Namespace) -> int:
    if not args.yes:
        answer = input(
            f"Remove Plaid item for profile {args.profile!r}? This is irreversible. y/N: "
        )
        if answer.strip().lower() != "y":
            print("Not confirmed; nothing removed.")
            return 1
    client.remove_item(args.profile)
    print(f"Removed Plaid item for profile {args.profile!r}.")
    return 0


def _cmd_categories(args: argparse.Namespace) -> int:
    # Imported here so the other commands don't pay for beancount's printer.
    from beancount.parser import printer

    entries = open_entries(
        read_taxonomy(args.taxonomy), date=args.date, include_transfers=args.include_transfers
    )
    text = "\n".join(printer.format_entry(entry) for entry in entries)
    if args.output == "-":
        sys.stdout.write(text)
    else:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bean-yapp", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("set-token", help="store an access token for a profile")
    p.add_argument("profile")
    p.add_argument("--token", help="token value (prompted for if omitted)")
    p.set_defaults(func=_cmd_set_token)

    p = sub.add_parser("profiles", help="list profiles with a stored access token")
    p.set_defaults(func=_cmd_profiles)

    p = sub.add_parser("link-token", help="create a Plaid Link token")
    p.add_argument(
        "--product",
        dest="products",
        action="append",
        help="Plaid product to request (repeatable; default: transactions)",
    )
    p.add_argument("--update", metavar="PROFILE", help="create an update-mode token for PROFILE")
    p.set_defaults(func=_cmd_link_token)

    p = sub.add_parser("exchange", help="exchange a Link public token and store it")
    p.add_argument("profile")
    p.add_argument("public_token")
    p.set_defaults(func=_cmd_exchange)

    p = sub.add_parser("accounts", help="print accounts and balances as JSON")
    p.add_argument("profile")
    p.set_defaults(func=_cmd_accounts)

    p = sub.add_parser(
        "download",
        help="save raw Plaid responses as JSON for the importers",
        description=(
            "Save raw Plaid responses for PROFILE's accounts, one file per account "
            "and response page. kind 'transactions' = /transactions/get, "
            "'investments' = /investments/transactions/get (both over "
            "--start/--end), 'sync' = /transactions/sync continuing from each "
            "account's newest sync file in --output. Without --account, "
            "investment accounts are used for 'investments' and all others otherwise."
        ),
    )
    p.add_argument("profile")
    p.add_argument("kind", nargs="?", choices=KINDS, default="transactions")
    p.add_argument("-o", "--output", default=".", help="output directory (default: .)")
    p.add_argument("--start", type=datetime.date.fromisoformat, help="first date (YYYY-MM-DD)")
    p.add_argument("--end", type=datetime.date.fromisoformat, help="last date (default: today)")
    p.add_argument(
        "--days",
        type=int,
        default=30,
        help="days before --end when --start is omitted (default: 30)",
    )
    p.add_argument(
        "--account",
        action="append",
        metavar="ACCOUNT_ID",
        help="only this Plaid account id (repeatable; see `bean-yapp accounts`)",
    )
    p.add_argument("--cursor", help="sync: start from this cursor ('' = full history)")
    p.set_defaults(func=_cmd_download)

    p = sub.add_parser("remove", help="remove a profile's Item from Plaid (stops billing)")
    p.add_argument("profile")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(func=_cmd_remove)

    p = sub.add_parser(
        "categories",
        help="print an open directive for every personal finance category account",
        description=(
            "Print an open directive for every account Plaid's personal finance "
            "categories map to with the default CategoryMapper, with each category's "
            "description and icon as metadata. TAXONOMY is Plaid's CSV, a file or URL; "
            f"by default it is downloaded from {TAXONOMY_URL}. "
            "Use beancount_yapp.taxonomy.open_entries from Python for your own hierarchy."
        ),
    )
    p.add_argument(
        "taxonomy",
        nargs="?",
        default=TAXONOMY_URL,
        metavar="TAXONOMY",
        help="Plaid's PFC taxonomy CSV, a file or URL (default: download it from Plaid)",
    )
    p.add_argument("-o", "--output", default="-", help="output file (default: stdout)")
    p.add_argument(
        "--date",
        type=datetime.date.fromisoformat,
        default=datetime.date(2000, 1, 1),
        help="date of the directives (default: 2000-01-01)",
    )
    p.add_argument(
        "--include-transfers",
        action="store_true",
        help="also open the TRANSFER_IN / TRANSFER_OUT accounts",
    )

    return parser


def main(argv: Sequence[str] | None = None, client: PlaidClient | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "categories":  # needs no Plaid client or credentials
        return _cmd_categories(args)
    if getattr(args, "products", None) is None:
        args.products = ["transactions"]
    try:
        return int(args.func(client or PlaidClient.from_env(), args))
    except TokenNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
