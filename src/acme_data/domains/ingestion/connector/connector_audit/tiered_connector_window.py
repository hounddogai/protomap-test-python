"""Tiered connector windows: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredConnectorWindowStatus(StrEnum):
    """Where a tiered connector window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredConnectorWindow:
    """A tiered connector window as the connector team keeps it."""

    code: str
    name: str
    column: str
    version: int
    checksum: str
    rate: float
    country: str
    bytes_scanned: int
    timezone: str
    amount: float
    status: TieredConnectorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredConnectorWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredConnectorWindowStatus) -> bool:
        match self.status:
            case TieredConnectorWindowStatus.CREATED:
                return next_ == TieredConnectorWindowStatus.VALIDATED
            case TieredConnectorWindowStatus.VALIDATED:
                return next_ == TieredConnectorWindowStatus.PUBLISHED or next_ == TieredConnectorWindowStatus.RETIRED
            case TieredConnectorWindowStatus.PUBLISHED:
                match next_:
                    case TieredConnectorWindowStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredConnectorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered connector window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_total(self) -> float:
        return round(self.amount - self.rate, 2)

    def copy(self) -> TieredConnectorWindow:
        return TieredConnectorWindow(
            code=self.code,
            name=self.name,
            column=self.column,
            version=self.version,
            checksum=self.checksum,
            rate=self.rate,
            country=self.country,
            bytes_scanned=self.bytes_scanned,
            timezone=self.timezone,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_connector_window(code: str, name: str) -> TieredConnectorWindow:
    """Starts a tiered connector window in status created."""
    return TieredConnectorWindow(
        code=code,
        name=name,
        column="",
        version=0,
        checksum="",
        rate=0.0,
        country="",
        bytes_scanned=0,
        timezone="",
        amount=0.0,
        status=TieredConnectorWindowStatus.CREATED,
    )


class TieredConnectorWindowRule(Protocol):
    """A rule a tiered connector window must pass. Check returns its problems, or none."""

    def check(self, item: TieredConnectorWindow) -> list[str]: ...


@dataclass
class TieredConnectorWindowBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TieredConnectorWindow) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class TieredConnectorWindowColumnLengthRule:
    max_length: int

    def check(self, item: TieredConnectorWindow) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConnectorWindowAmountRangeRule:
    min: float
    max: float

    def check(self, item: TieredConnectorWindow) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredConnectorWindowVersionRangeRule:
    min: int
    max: int

    def check(self, item: TieredConnectorWindow) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredConnectorWindowRequiredCodeRule:
    message: str

    def check(self, item: TieredConnectorWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredConnectorWindowChecksumLengthRule:
    max_length: int

    def check(self, item: TieredConnectorWindow) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredConnectorWindowValidator:
    """Runs every rule of a tiered connector window."""

    rules: list[TieredConnectorWindowRule]

    def validate(self, item: TieredConnectorWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredConnectorWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredConnectorWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_connector_window_validator() -> TieredConnectorWindowValidator:
    return TieredConnectorWindowValidator(
        rules=[TieredConnectorWindowBytesScannedRangeRule(min=16, max=16), TieredConnectorWindowColumnLengthRule(max_length=80), TieredConnectorWindowAmountRangeRule(min=8.8, max=3092.2), TieredConnectorWindowVersionRangeRule(min=16, max=120), TieredConnectorWindowRequiredCodeRule(message="tiered connector window needs an entry"), TieredConnectorWindowChecksumLengthRule(max_length=1000)],
    )


class TieredConnectorWindowStore(Protocol):
    """Keeps tiered connector windows by code."""

    def find(self, code: str) -> TieredConnectorWindow | None: ...

    def save(self, item: TieredConnectorWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredConnectorWindow]: ...


@dataclass
class MemoryTieredConnectorWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredConnectorWindow]
    order: list[str]

    def find(self, code: str) -> TieredConnectorWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredConnectorWindow) -> None:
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

    def list(self) -> list[TieredConnectorWindow]:
        out: list[TieredConnectorWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_connector_window_store() -> TieredConnectorWindowStore:
    return MemoryTieredConnectorWindowStore(items={}, order=[])


@dataclass
class CachedTieredConnectorWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredConnectorWindowStore
    entries: dict[str, TieredConnectorWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredConnectorWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredConnectorWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredConnectorWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredConnectorWindow]:
        return self.inner.list()


def new_cached_tiered_connector_window_store(
    inner: MemoryTieredConnectorWindowStore,
    ttl: int,
    clock: Clock,
) -> TieredConnectorWindowStore:
    return CachedTieredConnectorWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredConnectorWindowQuery:
    """Selects tiered connector windows. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredConnectorWindow) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredConnectorWindow]) -> list[TieredConnectorWindow]:
        matched: list[TieredConnectorWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_connector_windows(
    store: TieredConnectorWindowStore,
    query: TieredConnectorWindowQuery,
) -> list[TieredConnectorWindow]:
    return query.apply(store.list())


class TieredConnectorWindowStep(Protocol):
    """One step of the tiered connector window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredConnectorWindow, value: float) -> float: ...


@dataclass
class PercentTieredConnectorWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredConnectorWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredConnectorWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredConnectorWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConnectorWindowBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: TieredConnectorWindow, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredTieredConnectorWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredConnectorWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredConnectorWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredConnectorWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTieredConnectorWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredConnectorWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredConnectorWindowEngine:
    """Runs the tiered connector window steps in order and keeps a trace of each."""

    steps: list[TieredConnectorWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredConnectorWindow) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredConnectorWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_connector_window_engine(flags: Registry) -> TieredConnectorWindowEngine:
    return TieredConnectorWindowEngine(
        steps=[PercentTieredConnectorWindowAdjuster(percent=5.0), FlaggedTieredConnectorWindowAdjuster(flags=flags, flag="tiered-connector-window-legacy", percent=-1.2), TieredConnectorWindowBytesScannedOffsetAdjuster(weight=0.87), TieredTieredConnectorWindowAdjuster(bounds=[2414.0, 6838.0, 8450.0, 8926.0], rates=[1.12, 1.16, 0.97, 1.15]), RoundingTieredConnectorWindowAdjuster(step=5.0), CapTieredConnectorWindowAdjuster(cap=47940.0)],
        trace=[],
        floor=2.5,
        ceiling=58129.7,
    )


@dataclass
class TieredConnectorWindowReport:
    """Totals of tiered connector windows by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_tiered_connector_window_report(
    title: str,
    items: list[TieredConnectorWindow],
    clock: Clock,
) -> TieredConnectorWindowReport:
    groups: dict[str, list[TieredConnectorWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredConnectorWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return TieredConnectorWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredConnectorWindowDesk:
    """Moves tiered connector windows through their life cycle and keeps a journal of what it did."""

    store: TieredConnectorWindowStore
    validator: TieredConnectorWindowValidator
    clock: Clock
    journal: list[str]
    engine: TieredConnectorWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered connector window {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredConnectorWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered connector window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredConnectorWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered connector window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_connector_window_desk(
    store: TieredConnectorWindowStore,
    clock: Clock,
    flags: Registry,
) -> TieredConnectorWindowDesk:
    return TieredConnectorWindowDesk(
        store=store,
        validator=default_tiered_connector_window_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_connector_window_engine(flags),
    )


def classify_tiered_connector_window(score: float) -> str:
    """Names the band a tiered connector window score falls in."""
    if score < 19.1:
        return "elevated"
    if score < 37.0:
        return "watch"
    if score < 90.5:
        return "ok"
    return "critical"


def normalize_tiered_connector_window_code(code: str) -> str:
    """Puts a tiered connector window code in its canonical TCW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCW-"):
        return clean
    return f"TCW-{clean.replace(' ', '-')}"
