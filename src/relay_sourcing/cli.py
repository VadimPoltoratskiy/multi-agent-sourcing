"""`relay` entry point: lazy dispatch to `bootstrap.<module>.main(argv_tail)` (A12, CROSS-PLAN P13).

The CLI never parses a subcommand's flags; each module owns them. A module that does not exist
yet exits 4 ("not implemented yet (<owner phase>)"); an ImportError inside a module that exists
is never masked.
"""

import importlib
import sys
from collections.abc import Sequence

DISPATCH: dict[str, tuple[str, str]] = {
    "demo": ("relay_sourcing.bootstrap.demo", "P00"),
    "db": ("relay_sourcing.bootstrap.db", "P00"),
    "synth": ("relay_sourcing.bootstrap.synth", "P02"),
    "train": ("relay_sourcing.bootstrap.train", "P02"),
    "serve-slack": ("relay_sourcing.bootstrap.slack", "P04"),
    "decide": ("relay_sourcing.bootstrap.decide", "P04"),
    "expire": ("relay_sourcing.bootstrap.expire", "P04"),
    "run": ("relay_sourcing.bootstrap.run", "P05"),
    "schedule": ("relay_sourcing.bootstrap.schedule", "P05"),
    "kill": ("relay_sourcing.bootstrap.kill", "P05"),
    "ops-report": ("relay_sourcing.bootstrap.ops_report", "P05"),
    "eval": ("relay_sourcing.bootstrap.eval", "P06"),
    "refit": ("relay_sourcing.bootstrap.refit", "P06"),
    "sales": ("relay_sourcing.bootstrap.sales", "P06"),
}


def _usage() -> str:
    return "usage: relay <command> [args...]\ncommands: " + ", ".join(sorted(DISPATCH))


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(_usage(), file=sys.stderr)
        return 2
    command = args[0]
    target = DISPATCH.get(command)
    if target is None:
        print(f"relay: unknown command {command!r}\n{_usage()}", file=sys.stderr)
        return 2
    module_name, owner = target
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name == module_name:
            print(f"relay {command}: not implemented yet ({owner})", file=sys.stderr)
            return 4
        raise
    return int(module.main(args[1:]))


if __name__ == "__main__":
    raise SystemExit(main())
