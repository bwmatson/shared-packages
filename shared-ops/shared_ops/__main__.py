"""`uv run python -m shared_ops sync <directory> <script>...`"""

import argparse
from pathlib import Path

from shared_ops.scripts_sync import SCRIPT_NAMES, sync_script


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m shared_ops")
    commands = parser.add_subparsers(dest="command", required=True)
    sync = commands.add_parser("sync", help="write or refresh committed copies of scripts")
    sync.add_argument("directory", type=Path)
    sync.add_argument("names", nargs="+", choices=SCRIPT_NAMES, metavar="script")
    return parser


def main() -> None:
    args = _parser().parse_args()
    for name in args.names:
        print(sync_script(name, args.directory))


if __name__ == "__main__":
    main()
