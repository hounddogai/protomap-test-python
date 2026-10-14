"""Strict steward notices: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictStewardNoticeStatus(StrEnum):
    """Where a strict steward notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictStewardNotice:
    """A strict steward notice as the steward team keeps it."""

    code: str
    title: str
    channel: str
    feature_name: str
    accuracy: float
    status: StrictStewardNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictStewardNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictStewardNoticeStatus) -> bool:
        match self.status:
            case StrictStewardNoticeStatus.PROPOSED:
                return next_ == StrictStewardNoticeStatus.APPROVED or next_ == StrictStewardNoticeStatus.WITHDRAWN
            case StrictStewardNoticeStatus.APPROVED:
                match next_:
                    case StrictStewardNoticeStatus.WITHDRAWN:
                        return True
                return False
            case StrictStewardNoticeStatus.REJECTED:
                match next_:
                    case StrictStewardNoticeStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictStewardNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict steward notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> StrictStewardNotice:
        return StrictStewardNotice(
            code=self.code,
            title=self.title,
            channel=self.channel,
            feature_name=self.feature_name,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_steward_notice(code: str, title: str) -> StrictStewardNotice:
    """Starts a strict steward notice in status proposed."""
    return StrictStewardNotice(
        code=code,
        title=title,
        channel="",
        feature_name="",
        accuracy=0.0,
        status=StrictStewardNoticeStatus.PROPOSED,
    )


class StrictStewardNoticeRule(Protocol):
    """A rule a strict steward notice must pass. Check returns its problems, or none."""

    def check(self, item: StrictStewardNotice) -> list[str]: ...


@dataclass
class StrictStewardNoticeFeatureNameLengthRule:
    max_length: int

    def check(self, item: StrictStewardNotice) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictStewardNoticeAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: StrictStewardNotice) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictStewardNoticeRequiredCodeRule:
    message: str

    def check(self, item: StrictStewardNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardNoticeRequiredFeatureNameRule:
    message: str

    def check(self, item: StrictStewardNotice) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardNoticeValidator:
    """Runs every rule of a strict steward notice."""

    rules: list[StrictStewardNoticeRule]

    def validate(self, item: StrictStewardNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictStewardNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictStewardNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_steward_notice_validator() -> StrictStewardNoticeValidator:
    return StrictStewardNoticeValidator(
        rules=[StrictStewardNoticeFeatureNameLengthRule(max_length=32), StrictStewardNoticeAccuracyRangeRule(min=5.3, max=4929.8), StrictStewardNoticeRequiredCodeRule(message="strict steward notice needs a value"), StrictStewardNoticeRequiredFeatureNameRule(message="strict steward notice needs an entry")],
    )


class StrictStewardNoticeStore(Protocol):
    """Keeps strict steward notices by code."""

    def find(self, code: str) -> StrictStewardNotice | None: ...

    def save(self, item: StrictStewardNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictStewardNotice]: ...


@dataclass
class MemoryStrictStewardNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictStewardNotice]
    order: list[str]

    def find(self, code: str) -> StrictStewardNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictStewardNotice) -> None:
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

    def list(self) -> list[StrictStewardNotice]:
        out: list[StrictStewardNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_steward_notice_store() -> StrictStewardNoticeStore:
    return MemoryStrictStewardNoticeStore(items={}, order=[])


@dataclass
class CachedStrictStewardNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictStewardNoticeStore
    entries: dict[str, StrictStewardNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictStewardNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictStewardNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictStewardNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictStewardNotice]:
        return self.inner.list()


def new_cached_strict_steward_notice_store(
    inner: MemoryStrictStewardNoticeStore,
    ttl: int,
    clock: Clock,
) -> StrictStewardNoticeStore:
    return CachedStrictStewardNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictStewardNoticeQuery:
    """Selects strict steward notices. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictStewardNotice) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictStewardNotice]) -> list[StrictStewardNotice]:
        matched: list[StrictStewardNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_steward_notices(
    store: StrictStewardNoticeStore,
    query: StrictStewardNoticeQuery,
) -> list[StrictStewardNotice]:
    return query.apply(store.list())


class StrictStewardNoticeAdjuster(Protocol):
    """One step of the strict steward notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictStewardNotice, value: float) -> float: ...


@dataclass
class RoundingStrictStewardNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictStewardNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictStewardNoticeAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: StrictStewardNotice, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapStrictStewardNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictStewardNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStrictStewardNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictStewardNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictStewardNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictStewardNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictStewardNoticeEngine:
    """Runs the strict steward notice steps in order and keeps a trace of each."""

    steps: list[StrictStewardNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictStewardNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictStewardNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_steward_notice_engine(flags: Registry) -> StrictStewardNoticeEngine:
    return StrictStewardNoticeEngine(
        steps=[RoundingStrictStewardNoticeAdjuster(step=5.0), StrictStewardNoticeAccuracyOffsetAdjuster(weight=1.51), CapStrictStewardNoticeAdjuster(cap=12572.0), FlaggedStrictStewardNoticeAdjuster(flags=flags, flag="strict-steward-notice-batched", percent=7.5), TieredStrictStewardNoticeAdjuster(bounds=[6398.0, 8321.0, 8359.0, 9256.0], rates=[1.11, 1.16, 1.0, 0.84])],
        trace=[],
        floor=1.2,
        ceiling=41414.2,
    )


@dataclass
class StrictStewardNoticeView:
    """How screens and exports show a strict steward notice."""

    code: str
    title: str
    channel: str
    feature_name: str
    accuracy: str
    status_label: str


def to_strict_steward_notice_view(item: StrictStewardNotice) -> StrictStewardNoticeView:
    return StrictStewardNoticeView(
        code=item.code,
        title=truncate(item.title, 40),
        channel=truncate(item.channel, 40),
        feature_name=truncate(item.feature_name, 80),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_steward_notice_views(items: list[StrictStewardNotice]) -> list[StrictStewardNoticeView]:
    views: list[StrictStewardNoticeView] = []
    for item in items:
        views.append(to_strict_steward_notice_view(item))
    return views


def sum_strict_steward_notice_view(view: StrictStewardNoticeView) -> float:
    parsed_accuracy = float(view.accuracy)
    return parsed_accuracy


@dataclass
class StrictStewardNoticeReport:
    """Totals of strict steward notices by channel."""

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


def build_strict_steward_notice_report(
    title: str,
    items: list[StrictStewardNotice],
    clock: Clock,
) -> StrictStewardNoticeReport:
    groups: dict[str, list[StrictStewardNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictStewardNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StrictStewardNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_steward_notice_code(code: str) -> str:
    """Puts a strict steward notice code in its canonical SSN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSN-"):
        return clean
    return f"SSN-{clean.replace(' ', '-')}"


def merge_strict_steward_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
