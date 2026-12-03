"""``yapp`` command line: manage stored tokens and Plaid Items."""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from collections.abc import Sequence
from getpass import getpass

from .client import PlaidClient
from .export import KINDS, latest_sync_cursor, to_plain, write_response
from .tokens import TokenNotFoundError


def _cmd_set_token(client: PlaidClient, args: argparse.Namespace) -> int:
    token = args.token or getpass(prompt="Access token: ")
    if not token:
        print("No token given; nothing stored.", file=sys.stderr)
        return 1
    client.tokens.set(args.profile, token)
    print(f"Stored access token for profile {args.profile!r}.")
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


def _cmd_download(client: PlaidClient, args: argparse.Namespace) -> int:
    if args.kind == "sync":
        cursor = (
            args.cursor
            if args.cursor is not None
            else latest_sync_cursor(args.output, args.profile)
        )
        response = client.sync_transactions(args.profile, cursor)
    else:
        end = args.end or datetime.date.today()
        start = args.start or end - datetime.timedelta(days=args.days)
        if args.kind == "investments":
            response = client.get_investment_transactions(args.profile, start, end)
        else:
            response = client.get_transactions(args.profile, start, end)
    print(write_response(response, args.output, args.profile, args.kind))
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="yapp", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("set-token", help="store an access token for a profile")
    p.add_argument("profile")
    p.add_argument("--token", help="token value (prompted for if omitted)")
    p.set_defaults(func=_cmd_set_token)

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
        help="save a raw Plaid response as JSON for the importers",
        description=(
            "Save one Plaid response for PROFILE as <date>.<profile>.<kind>.json. "
            "kind 'transactions' = /transactions/get, 'investments' = "
            "/investments/transactions/get (both over --start/--end), 'sync' = "
            "/transactions/sync continuing from the newest sync file in --output."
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
    p.add_argument("--cursor", help="sync: start from this cursor ('' = full history)")
    p.set_defaults(func=_cmd_download)

    p = sub.add_parser("remove", help="remove a profile's Item from Plaid (stops billing)")
    p.add_argument("profile")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(func=_cmd_remove)

    return parser


def main(argv: Sequence[str] | None = None, client: PlaidClient | None = None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "products", None) is None:
        args.products = ["transactions"]
    try:
        return int(args.func(client or PlaidClient(), args))
    except TokenNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
