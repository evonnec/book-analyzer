"""Core order book logic: no I/O, no parsing.

Money is exact: prices are integers in units of 10**-PRICE_DECIMALS (#8).
"""

from bisect import bisect_left, insort
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

__all__ = [
    "PRICE_DECIMALS",
    "PRICE_SCALE",
    "AddMessage",
    "Book",
    "Message",
    "MessageError",
    "Order",
    "ReduceMessage",
    "Side",
    "Total",
    "Update",
    "cents",
]

PRICE_DECIMALS: Final = 6
PRICE_SCALE: Final = 10**PRICE_DECIMALS
_HALF_CENT: Final = PRICE_SCALE // 200
_CENT: Final = PRICE_SCALE // 100


class MessageError(ValueError):
    """An erroneous message (#9): it is reported and skipped, and changes nothing."""


type Total = int | None
"""A running total in price units, or None when the book holds fewer shares than the target."""


def cents(total: int) -> int:
    """`total` (price units, >= 0) rounded half up to whole cents."""
    return (total + _HALF_CENT) // _CENT


class Side(StrEnum):
    """Side of an order, valued by its single-letter code in the message log."""

    BUY = "B"
    SELL = "S"


@dataclass(slots=True)
class Order:
    """A resting order."""

    order_id: str
    price: int
    side: Side
    size: int


@dataclass(slots=True, frozen=True)
class AddMessage:
    """Add an order to the book."""

    timestamp: str
    order_id: str
    side: Side
    price: int
    size: int


@dataclass(slots=True, frozen=True)
class ReduceMessage:
    """Reduce the size of an existing order."""

    timestamp: str
    order_id: str
    size: int


type Message = AddMessage | ReduceMessage


@dataclass(slots=True, frozen=True)
class Update:
    """A changed total: BUY is the expense to buy, SELL the income from selling."""

    timestamp: str
    side: Side
    total: Total


def _printed(total: Total) -> int | None:
    """What a total prints as: the change rule compares this, not the exact total."""
    return None if total is None else cents(total)


class Levels:
    """One side of the book: shares aggregated by price level, kept best price first.

    Bid prices are stored negated, so both sides iterate best-first in ascending key order.
    """

    __slots__ = ("_keys", "_shares", "_sign")

    def __init__(self, *, highest_first: bool) -> None:
        self._sign: Final = -1 if highest_first else 1
        self._shares: dict[int, int] = {}  # key (signed price) -> shares at that price
        self._keys: list[int] = []  # the keys of _shares, sorted: best price first

    def __len__(self) -> int:
        """The number of price levels."""
        return len(self._keys)

    def add(self, price: int, size: int) -> None:
        key = self._sign * price
        if key in self._shares:
            self._shares[key] += size
        else:
            self._shares[key] = size
            insort(self._keys, key)

    def remove(self, price: int, size: int) -> None:
        """Take `size` shares (at most what the level holds) away from the level at `price`."""
        key = self._sign * price
        left = self._shares[key] - size
        if left > 0:
            self._shares[key] = left
        else:
            del self._shares[key]
            del self._keys[bisect_left(self._keys, key)]

    def fill(self, target_size: int) -> Total:
        """The cost of `target_size` shares taken best price first, or None if there are fewer."""
        total = 0
        remaining = target_size
        for key in self._keys:
            taken = min(self._shares[key], remaining)
            total += taken * key
            remaining -= taken
            if remaining == 0:
                return self._sign * total
        return None


class Book:
    """Resting orders by id, plus the bid and ask price levels they add up to."""

    def __init__(self, target_size: int) -> None:
        self._target_size: Final = target_size
        self._orders: dict[str, Order] = {}
        self._bids = Levels(highest_first=True)
        self._asks = Levels(highest_first=False)
        # What apply() last reported for each total, as printed (None: NA)
        self._reported: dict[Side, int | None] = {Side.BUY: None, Side.SELL: None}

    def get_expense(self) -> Total:
        """Total expense to buy the target size, taking asks lowest price first."""
        return self._asks.fill(self._target_size)

    def get_income(self) -> Total:
        """Total income from selling the target size, hitting bids highest price first."""
        return self._bids.fill(self._target_size)

    def _levels(self, side: Side) -> Levels:
        return self._bids if side == Side.BUY else self._asks

    def create_add_order(self, order_id: str, price: int, side: Side, size: int) -> None:
        """Add an order to the book."""
        self._orders[order_id] = Order(order_id=order_id, price=price, side=side, size=size)
        self._levels(side).add(price, size)

    def create_reduce_order(self, order_id: str, size: int) -> None:
        """Reduce an existing order by size; reducing by its remaining size or more removes it."""
        order = self._orders[order_id]
        taken = min(size, order.size)
        self._levels(order.side).remove(order.price, taken)
        order.size -= taken
        if order.size == 0:
            del self._orders[order_id]

    def apply(self, message: Message) -> tuple[Update, ...]:
        """Apply a message and return the total it changed, if any.

        Raises MessageError, before changing anything, for a reduce of an unknown id or an
        add of an id that is live.

        A message changes one side of the book, so only that side's total is recomputed (#10):
        a bid changes the income (an `S` update), an ask the expense (a `B` update). The total
        changes when its printed value (rounded half up to cents) differs from the one this
        method last reported; changes made with `create_*_order` directly are not reported.
        """
        match message:
            case AddMessage(order_id=order_id, side=side, price=price, size=size):
                if order_id in self._orders:
                    raise MessageError(f"order id {order_id!r} is already live")
                self.create_add_order(order_id=order_id, price=price, side=side, size=size)
            case ReduceMessage(order_id=order_id, size=size):
                if order_id not in self._orders:
                    raise MessageError(f"unknown order id {order_id!r}")
                side = self._orders[order_id].side
                self.create_reduce_order(order_id=order_id, size=size)

        if side == Side.BUY:
            report, total = Side.SELL, self.get_income()
        else:
            report, total = Side.BUY, self.get_expense()
        printed = _printed(total)
        if printed == self._reported[report]:
            return ()
        self._reported[report] = printed
        return (Update(message.timestamp, report, total),)
