"""Run the book analyzer: `book-analyzer TARGET_SIZE < messages`.

Exit status: 0 when all input was processed, 1 when it was but --strict is set and a message was
rejected, 2 for a usage error, 130 when interrupted (Ctrl-C) and 141 when the reader of standard
output went away (`book-analyzer 1 < log | head`).
"""

import argparse
import io
import os
import sys
from collections.abc import Sequence
from contextlib import suppress
from typing import Final, NoReturn, TextIO

from book_analyzer.cli import run

EXIT_OK: Final = 0
EXIT_REJECTED: Final = 1  # --strict, and at least one message was rejected
EXIT_USAGE: Final = 2
EXIT_INTERRUPTED: Final = 130  # 128 + SIGINT
EXIT_BROKEN_PIPE: Final = 141  # 128 + SIGPIPE


def target_size(text: str) -> int:
    """A positive integer in ASCII digits: no sign, spaces, underscores or other digits."""
    if not (text.isascii() and text.isdigit()) or int(text) < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer, not {text!r}")
    return int(text)


def warning_limit(text: str) -> int:
    """A count of warnings: an integer in ASCII digits, 0 or more."""
    if not (text.isascii() and text.isdigit()):
        raise argparse.ArgumentTypeError(f"must be a whole number, not {text!r}")
    return int(text)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="book-analyzer",
        description=(
            "Read a limit order book message log on stdin and print the expense of buying and "
            "the income from selling TARGET_SIZE shares whenever either changes."
        ),
    )
    parser.add_argument(
        "target_size",
        metavar="TARGET_SIZE",
        type=target_size,
        help="number of shares to price, a positive integer",
    )
    parser.add_argument(
        "--line-buffered",
        action="store_true",
        help="write each result line as soon as it is known, for a live feed "
        "(by default results are buffered, which is faster)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit with status 1 if any message was rejected (all input is still processed)",
    )
    parser.add_argument(
        "--max-warnings",
        metavar="N",
        type=warning_limit,
        help="print at most N per-line warnings; the summary still counts every rejected message",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse argv (default: sys.argv[1:]), process stdin, and return the exit status."""
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as stop:  # argparse has printed --help, or a usage error on stderr
        return EXIT_USAGE if stop.code else EXIT_OK
    if isinstance(sys.stdin, io.TextIOWrapper):
        # Undecodable bytes become per-line warnings instead of aborting the run.
        sys.stdin.reconfigure(errors="surrogateescape")
    if args.line_buffered and isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    try:
        counts = run(
            input_file=sys.stdin,
            output_file=sys.stdout,
            error_file=sys.stderr,
            target_size=args.target_size,
            max_warnings=args.max_warnings,
        )
        sys.stdout.flush()
    except BrokenPipeError:
        _discard_output(sys.stdout, sys.stderr)
        return EXIT_BROKEN_PIPE
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    return EXIT_REJECTED if args.strict and counts.rejected else EXIT_OK


def _discard_output(*streams: TextIO) -> None:
    """Point the streams at /dev/null, so flushing them at exit cannot fail on a closed pipe."""
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        for stream in streams:
            # A stream without a usable file descriptor (StringIO, closed, None) is left alone.
            with suppress(OSError, ValueError, AttributeError):
                os.dup2(devnull, stream.fileno())
    finally:
        os.close(devnull)


def entry() -> NoReturn:
    """The console script: exit with the status that main() returns."""
    sys.exit(main())


if __name__ == "__main__":
    entry()
