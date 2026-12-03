"""Allow ``python -m agy_run`` as an alias of the ``agy-run`` command."""

from agy_run.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
