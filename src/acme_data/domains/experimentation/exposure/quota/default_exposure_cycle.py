"""Default exposure cycles: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultExposureCycleStatus(StrEnum):
    """Where a default exposure cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultExposureCycle:
    """A default exposure cycle. Its code is unique within a tenant."""

    code: str
    title: str
    channel: str
    archived: bool
    minimum: float
    ends_at: int
    margin: float
    status: DefaultExposureCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExposureCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultExposureCycleStatus) -> bool:
        match self.status:
            case DefaultExposureCycleStatus.PROPOSED:
                return next_ == DefaultExposureCycleStatus.REJECTED or next_ == DefaultExposureCycleStatus.WITHDRAWN
            case DefaultExposureCycleStatus.APPROVED:
                return next_ == DefaultExposureCycleStatus.WITHDRAWN
            case DefaultExposureCycleStatus.REJECTED:
                match next_:
                    case DefaultExposureCycleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultExposureCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default exposure cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(self.margin + float(self.ends_at), 2)

    def copy(self) -> DefaultExposureCycle:
        return DefaultExposureCycle(
            code=self.code,
            title=self.title,
            channel=self.channel,
            archived=self.archived,
            minimum=self.minimum,
            ends_at=self.ends_at,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_default_exposure_cycle(code: str, title: str) -> DefaultExposureCycle:
    """Starts a default exposure cycle in status proposed."""
    return DefaultExposureCycle(
        code=code,
        title=title,
        channel="",
        archived=False,
        minimum=0.0,
        ends_at=0,
        margin=0.0,
        status=DefaultExposureCycleStatus.PROPOSED,
    )


class DefaultExposureCycleRule(Protocol):
    """A rule a default exposure cycle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExposureCycle) -> list[str]: ...


@dataclass
class DefaultExposureCycleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultExposureCycle) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class DefaultExposureCycleChannelLengthRule:
    max_length: int

    def check(self, item: DefaultExposureCycle) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExposureCycleRequiredCodeRule:
    message: str

    def check(self, item: DefaultExposureCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExposureCycleMarginRangeRule:
    min: float
    max: float

    def check(self, item: DefaultExposureCycle) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class DefaultExposureCycleCodeLengthRule:
    max_length: int

    def check(self, item: DefaultExposureCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExposureCycleValidator:
    """Runs every rule of a default exposure cycle."""

    rules: list[DefaultExposureCycleRule]

    def validate(self, item: DefaultExposureCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultExposureCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExposureCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_exposure_cycle_validator() -> DefaultExposureCycleValidator:
    return DefaultExposureCycleValidator(
        rules=[DefaultExposureCycleEndsAtRangeRule(min=255, max=1000), DefaultExposureCycleChannelLengthRule(max_length=16), DefaultExposureCycleRequiredCodeRule(message="default exposure cycle needs an entry"), DefaultExposureCycleMarginRangeRule(min=8.3, max=66.0), DefaultExposureCycleCodeLengthRule(max_length=86400)],
    )


class DefaultExposureCycleStore(Protocol):
    """Keeps default exposure cycles by code."""

    def find(self, code: str) -> DefaultExposureCycle | None: ...

    def save(self, item: DefaultExposureCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExposureCycle]: ...


@dataclass
class MemoryDefaultExposureCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExposureCycle]
    order: list[str]

    def find(self, code: str) -> DefaultExposureCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExposureCycle) -> None:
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

    def list(self) -> list[DefaultExposureCycle]:
        out: list[DefaultExposureCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_exposure_cycle_store() -> DefaultExposureCycleStore:
    return MemoryDefaultExposureCycleStore(items={}, order=[])


@dataclass
class CachedDefaultExposureCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExposureCycleStore
    entries: dict[str, DefaultExposureCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExposureCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExposureCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExposureCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExposureCycle]:
        return self.inner.list()


def new_cached_default_exposure_cycle_store(
    inner: MemoryDefaultExposureCycleStore,
    ttl: int,
    clock: Clock,
) -> DefaultExposureCycleStore:
    return CachedDefaultExposureCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExposureCycleQuery:
    """Selects default exposure cycles. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExposureCycle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExposureCycle]) -> list[DefaultExposureCycle]:
        matched: list[DefaultExposureCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_exposure_cycles(
    store: DefaultExposureCycleStore,
    query: DefaultExposureCycleQuery,
) -> list[DefaultExposureCycle]:
    return query.apply(store.list())


class DefaultExposureCycleModifier(Protocol):
    """One step of the default exposure cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExposureCycle, value: float) -> float: ...


@dataclass
class TieredDefaultExposureCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultExposureCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultExposureCycleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: DefaultExposureCycle, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class ChannelDefaultExposureCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DefaultExposureCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultExposureCycleEngine:
    """Runs the default exposure cycle steps in order and keeps a trace of each."""

    steps: list[DefaultExposureCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultExposureCycle) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultExposureCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_exposure_cycle_engine() -> DefaultExposureCycleEngine:
    return DefaultExposureCycleEngine(
        steps=[TieredDefaultExposureCycleAdjuster(bounds=[4042.0, 6002.0], rates=[0.9, 0.91]), DefaultExposureCycleEndsAtOffsetAdjuster(weight=0.42), ChannelDefaultExposureCycleAdjuster(factors={"north": 1.31})],
        trace=[],
        floor=3.2,
        ceiling=73519.9,
    )


@dataclass
class DefaultExposureCycleView:
    """How screens and exports show a default exposure cycle."""

    code: str
    title: str
    channel: str
    archived: str
    minimum: str
    ends_at: str
    margin_text: str
    status_label: str


def to_default_exposure_cycle_view(item: DefaultExposureCycle) -> DefaultExposureCycleView:
    return DefaultExposureCycleView(
        code=truncate(item.code, 120),
        title=item.title,
        channel=truncate(item.channel, 64),
        archived=f"{item.archived}",
        minimum=format(item.minimum, ".2f"),
        ends_at=str(item.ends_at),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_exposure_cycle_views(items: list[DefaultExposureCycle]) -> list[DefaultExposureCycleView]:
    views: list[DefaultExposureCycleView] = []
    for item in items:
        views.append(to_default_exposure_cycle_view(item))
    return views


def sum_default_exposure_cycle_view(view: DefaultExposureCycleView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_ends_at = int(view.ends_at)
    parsed_margin = float(view.margin_text)
    return parsed_minimum + float(parsed_ends_at) + parsed_margin


@dataclass
class DefaultExposureCycleReport:
    """Totals of default exposure cycles by channel."""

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


def build_default_exposure_cycle_report(
    title: str,
    items: list[DefaultExposureCycle],
    clock: Clock,
) -> DefaultExposureCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultExposureCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_exposure_cycle_code(code: str) -> str:
    """Puts a default exposure cycle code in its canonical DEC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DEC-"):
        return clean
    return f"DEC-{clean.replace(' ', '-')}"


def default_exposure_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57484.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57484.0:
            break
        spent += amount
        accepted += 1
    return accepted
