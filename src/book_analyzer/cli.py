"""Command line layer: parse the message log from a stream and print the core's updates."""

import re
from dataclasses import dataclass
from typing import TextIO

from book_analyzer.book import (
    PRICE_DECIMALS,
    PRICE_SCALE,
    AddMessage,
    Book,
    Message,
    MessageError,
    ReduceMessage,
    Side,
    Update,
    cents,
)

__all__ = ["Counts", "MessageError", "format_update", "parse_line", "parse_price", "run"]

_DIGITS = re.compile(r"[0-9]+")
_SEPARATOR = re.compile(r"[ \t]+")
_OTHER_WHITESPACE = re.compile(r"[^\S \t]")  # whitespace that is neither a space nor a tab
_PRICE = re.compile(rf"([0-9]+)(?:\.([0-9]{{1,{PRICE_DECIMALS}}}))?")
_BOM = "\ufeff"


def _int(text: str, field: str) -> int:
    """`int(text)` for ASCII digits; more digits than Python converts is a MessageError (#24)."""
    try:
        return int(text)
    except ValueError:  # longer than sys.get_int_max_str_digits()
        raise MessageError(f"{field} has too many digits ({len(text)})") from None


def parse_price(text: str) -> int:
    """Parse an ASCII decimal price exactly into integer price units (never via float)."""
    match = _PRICE.fullmatch(text)
    if match is None:
        raise MessageError(f"invalid price {text!r}")
    whole, fraction = match.group(1), match.group(2) or ""
    price = _int(whole, "price") * PRICE_SCALE + int(fraction.ljust(PRICE_DECIMALS, "0"))
    if price <= 0:
        raise MessageError(f"price must be positive: {text!r}")
    return price


def _size(text: str) -> int:
    if not _DIGITS.fullmatch(text) or (size := _int(text, "size")) <= 0:
        raise MessageError(f"invalid size {text!r}")
    return size


def parse_line(line: str) -> Message:
    """Parse one log line; raise MessageError when it is not a valid message."""
    text = line.strip(" \t\r\n")
    if not text:
        raise MessageError("blank line")
    if other := _OTHER_WHITESPACE.search(text):
        raise MessageError(f"fields must be separated by spaces or tabs, not {other.group()!r}")
    fields = _SEPARATOR.split(text)
    if not _DIGITS.fullmatch(fields[0]):
        raise MessageError(f"invalid timestamp {fields[0]!r}")
    match fields:
        case [timestamp, "R", order_id, size]:
            return ReduceMessage(timestamp=timestamp, order_id=order_id, size=_size(size))
        case [timestamp, "A", order_id, side, price, size]:
            if side not in ("B", "S"):
                raise MessageError(f"invalid side {side!r}")
            return AddMessage(
                timestamp=timestamp,
                order_id=order_id,
                price=parse_price(price),
                side=Side(side),
                size=_size(size),
            )
        case _:
            raise MessageError("expected `ts A id side price size` or `ts R id size`")


def format_total(total: int | None) -> str:
    """`NA`, or the total rounded half up to cents with exactly two decimals."""
    if total is None:
        return "NA"
    rounded = cents(total)
    return f"{rounded // 100}.{rounded % 100:02d}"


def format_update(update: Update) -> str:
    """Format an update as `timestamp side total` with a trailing newline."""
    return f"{update.timestamp} {update.side} {format_total(update.total)}\n"


@dataclass(frozen=True, slots=True)
class Counts:
    """How many messages (input lines) `run` read, and how many of them it rejected."""

    messages: int
    rejected: int


def run(
    input_file: TextIO,
    output_file: TextIO,
    error_file: TextIO,
    target_size: int,
    max_warnings: int | None = None,
) -> Counts:
    """Process input_file: changed totals go to output_file, warnings to error_file.

    Each rejected message gets a warning, up to `max_warnings` of them (None: no limit). If any
    message was rejected, one summary line with the exact count ends error_file (#14).
    """
    book = Book(target_size=target_size)
    line_number = rejected = 0
    for line_number, line in enumerate(input_file, start=1):  # one line at a time (#12)
        text = line.removeprefix(_BOM) if line_number == 1 else line
        try:
            updates = book.apply(parse_line(text))
        except MessageError as error:
            rejected += 1
            if max_warnings is None or rejected <= max_warnings:
                raw = line.rstrip("\n")
                error_file.write(f"warning: line {line_number}: {error}: {raw!r}\n")
            continue
        for update in updates:
            output_file.write(format_update(update))
    if rejected:
        error_file.write(_summary(rejected, line_number, max_warnings))
    return Counts(messages=line_number, rejected=rejected)


def _summary(rejected: int, messages: int, max_warnings: int | None) -> str:
    shown = "" if max_warnings is None or rejected <= max_warnings else f", {max_warnings} shown"
    return f"book-analyzer: rejected {rejected} of {messages} messages{shown}\n"
