"""Command line interface."""

import argparse


def build_parser():
    parser = argparse.ArgumentParser(prog="acme")
    sub = parser.add_subparsers(dest="command")
    sync = sub.add_parser("sync", help="Sync orders to disk")
    sync.add_argument("--workers", type=int, default=4, help="number of parallel workers")
    sync.add_argument("--dry-run", action="store_true", help="show what would change")
    return parser
