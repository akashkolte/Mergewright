"""Entry point of `python -m mergewright` and the `mergewright` script."""

import sys

from mergewright.cli import main

if __name__ == "__main__":
    sys.exit(main())
