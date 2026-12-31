"""Checks config files from the command line: python -m ringwell.config FILE..."""

import argparse
import sys
from pathlib import Path

from ringwell.config.loader import ConfigError, load_config


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ringwell.config", description="Check business config files."
    )
    parser.add_argument("files", nargs="+", type=Path)

    failed = False
    for path in parser.parse_args().files:
        try:
            config = load_config(path)
        except ConfigError as error:
            print(error, file=sys.stderr)
            failed = True
        else:
            print(f"{path}: valid ({config.business.name})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
