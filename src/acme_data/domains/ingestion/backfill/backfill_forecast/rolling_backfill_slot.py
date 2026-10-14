"""Rolling backfill slots: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingBackfillSlotStatus(StrEnum):
    """Where a rolling backfill slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingBackfillSlot:
    """A rolling backfill slot as the backfill team keeps it."""

    code: str
    title: str
    expires_at: int
    name: str
    margin: float
    ends_at: int
    currency: str
    channel: str
    owner_team: str
    status: RollingBackfillSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingBackfillSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingBackfillSlotStatus) -> bool:
        match self.status:
            case RollingBackfillSlotStatus.NEW:
                match next_:
                    case RollingBackfillSlotStatus.RUNNING | RollingBackfillSlotStatus.DONE:
                        return True
                return False
            case RollingBackfillSlotStatus.QUEUED:
                match next_:
                    case RollingBackfillSlotStatus.DONE | RollingBackfillSlotStatus.FAILED:
                        return True
                return False
            case RollingBackfillSlotStatus.RUNNING:
                match next_:
                    case RollingBackfillSlotStatus.FAILED:
                        return True
                return False
            case RollingBackfillSlotStatus.DONE:
                return next_ == RollingBackfillSlotStatus.FAILED
        return False

    def move_to(self, next_: RollingBackfillSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling backfill slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.ends_at) - self.margin, 2)

    def copy(self) -> RollingBackfillSlot:
        return RollingBackfillSlot(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            name=self.name,
            margin=self.margin,
            ends_at=self.ends_at,
            currency=self.currency,
            channel=self.channel,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_backfill_slot(code: str, title: str) -> RollingBackfillSlot:
    """Starts a rolling backfill slot in status new."""
    return RollingBackfillSlot(
        code=code,
        title=title,
        expires_at=0,
        name="",
        margin=0.0,
        ends_at=0,
        currency="",
        channel="",
        owner_team="",
        status=RollingBackfillSlotStatus.NEW,
    )


class RollingBackfillSlotRule(Protocol):
    """A rule a rolling backfill slot must pass. Check returns its problems, or none."""

    def check(self, item: RollingBackfillSlot) -> list[str]: ...


@dataclass
class RollingBackfillSlotMarginRangeRule:
    min: float
    max: float

    def check(self, item: RollingBackfillSlot) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class RollingBackfillSlotRequiredCurrencyRule:
    message: str

    def check(self, item: RollingBackfillSlot) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBackfillSlotRequiredTitleRule:
    message: str

    def check(self, item: RollingBackfillSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBackfillSlotRequiredNameRule:
    message: str

    def check(self, item: RollingBackfillSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBackfillSlotAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RollingBackfillSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class RollingBackfillSlotNameLengthRule:
    max_length: int

    def check(self, item: RollingBackfillSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingBackfillSlotValidator:
    """Runs every rule of a rolling backfill slot."""

    rules: list[RollingBackfillSlotRule]

    def validate(self, item: RollingBackfillSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingBackfillSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingBackfillSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_backfill_slot_validator() -> RollingBackfillSlotValidator:
    return RollingBackfillSlotValidator(
        rules=[RollingBackfillSlotMarginRangeRule(min=5.7, max=2331.4), RollingBackfillSlotRequiredCurrencyRule(message="rolling backfill slot needs a value"), RollingBackfillSlotRequiredTitleRule(message="rolling backfill slot needs a value"), RollingBackfillSlotRequiredNameRule(message="rolling backfill slot needs this field"), RollingBackfillSlotAllowedTitleRule(allowed=["primary"]), RollingBackfillSlotNameLengthRule(max_length=64)],
    )


class RollingBackfillSlotStore(Protocol):
    """Keeps rolling backfill slots by code."""

    def find(self, code: str) -> RollingBackfillSlot | None: ...

    def save(self, item: RollingBackfillSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingBackfillSlot]: ...


@dataclass
class MemoryRollingBackfillSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingBackfillSlot]
    order: list[str]

    def find(self, code: str) -> RollingBackfillSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingBackfillSlot) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[RollingBackfillSlot]:
        out: list[RollingBackfillSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_backfill_slot_store() -> RollingBackfillSlotStore:
    return MemoryRollingBackfillSlotStore(items={}, order=[])


@dataclass
class CachedRollingBackfillSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingBackfillSlotStore
    entries: dict[str, RollingBackfillSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingBackfillSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingBackfillSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingBackfillSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingBackfillSlot]:
        return self.inner.list()


def new_cached_rolling_backfill_slot_store(
    inner: MemoryRollingBackfillSlotStore,
    ttl: int,
    clock: Clock,
) -> RollingBackfillSlotStore:
    return CachedRollingBackfillSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingBackfillSlotQuery:
    """Selects rolling backfill slots. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingBackfillSlot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingBackfillSlot]) -> list[RollingBackfillSlot]:
        matched: list[RollingBackfillSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_backfill_slots(
    store: RollingBackfillSlotStore,
    query: RollingBackfillSlotQuery,
) -> list[RollingBackfillSlot]:
    return query.apply(store.list())


@dataclass
class RollingBackfillSlotView:
    """How screens and exports show a rolling backfill slot."""

    code: str
    title: str
    expires_at: str
    name: str
    margin: str
    ends_at_text: str
    currency_text: str
    channel: str
    owner_team: str
    status_label: str


def to_rolling_backfill_slot_view(item: RollingBackfillSlot) -> RollingBackfillSlotView:
    return RollingBackfillSlotView(
        code=item.code,
        title=truncate(item.title, 120),
        expires_at=str(item.expires_at),
        name=item.name,
        margin=format(item.margin, ".2f"),
        ends_at_text=str(item.ends_at),
        currency_text=item.currency,
        channel=item.channel,
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_backfill_slot_views(items: list[RollingBackfillSlot]) -> list[RollingBackfillSlotView]:
    views: list[RollingBackfillSlotView] = []
    for item in items:
        views.append(to_rolling_backfill_slot_view(item))
    return views


def sum_rolling_backfill_slot_view(view: RollingBackfillSlotView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_margin = float(view.margin)
    parsed_ends_at = int(view.ends_at_text)
    return float(parsed_expires_at) + parsed_margin + float(parsed_ends_at)


@dataclass
class RollingBackfillSlotReport:
    """Totals of rolling backfill slots by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rolling_backfill_slot_report(
    title: str,
    items: list[RollingBackfillSlot],
    clock: Clock,
) -> RollingBackfillSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingBackfillSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rolling_backfill_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-backfill-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_backfill_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_rolling_backfill_slot_code(code: str) -> str:
    """Puts a rolling backfill slot code in its canonical RBS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RBS-"):
        return clean
    return f"RBS-{clean.replace(' ', '-')}"
