"""Capped query cost overrides: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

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


class CappedQueryCostOverrideStatus(StrEnum):
    """Where a capped query cost override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedQueryCostOverride:
    """One capped query cost override, with what the planners need to act on it."""

    code: str
    name: str
    capacity: int
    ratio: float
    reviewer: str
    accuracy: float
    status: CappedQueryCostOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQueryCostOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedQueryCostOverrideStatus) -> bool:
        match self.status:
            case CappedQueryCostOverrideStatus.REQUESTED:
                return next_ == CappedQueryCostOverrideStatus.EXPIRED
            case CappedQueryCostOverrideStatus.GRANTED:
                return next_ == CappedQueryCostOverrideStatus.REVOKED or next_ == CappedQueryCostOverrideStatus.EXPIRED
            case CappedQueryCostOverrideStatus.REVOKED:
                return next_ == CappedQueryCostOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: CappedQueryCostOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped query cost override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(self.accuracy * float(self.capacity), 2)

    def copy(self) -> CappedQueryCostOverride:
        return CappedQueryCostOverride(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            ratio=self.ratio,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_query_cost_override(code: str, name: str) -> CappedQueryCostOverride:
    """Starts a capped query cost override in status requested."""
    return CappedQueryCostOverride(
        code=code,
        name=name,
        capacity=0,
        ratio=0.0,
        reviewer="",
        accuracy=0.0,
        status=CappedQueryCostOverrideStatus.REQUESTED,
    )


class CappedQueryCostOverrideRule(Protocol):
    """A rule a capped query cost override must pass. Check returns its problems, or none."""

    def check(self, item: CappedQueryCostOverride) -> list[str]: ...


@dataclass
class CappedQueryCostOverrideRequiredCodeRule:
    message: str

    def check(self, item: CappedQueryCostOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryCostOverrideCodePrefixRule:
    prefix: str

    def check(self, item: CappedQueryCostOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedQueryCostOverrideRequiredNameRule:
    message: str

    def check(self, item: CappedQueryCostOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedQueryCostOverrideReviewerLengthRule:
    max_length: int

    def check(self, item: CappedQueryCostOverride) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryCostOverrideRatioRangeRule:
    min: float
    max: float

    def check(self, item: CappedQueryCostOverride) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedQueryCostOverrideCodeLengthRule:
    max_length: int

    def check(self, item: CappedQueryCostOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQueryCostOverrideValidator:
    """Runs every rule of a capped query cost override."""

    rules: list[CappedQueryCostOverrideRule]

    def validate(self, item: CappedQueryCostOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedQueryCostOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQueryCostOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_query_cost_override_validator() -> CappedQueryCostOverrideValidator:
    return CappedQueryCostOverrideValidator(
        rules=[CappedQueryCostOverrideRequiredCodeRule(message="capped query cost override needs this field"), CappedQueryCostOverrideCodePrefixRule(prefix="X"), CappedQueryCostOverrideRequiredNameRule(message="capped query cost override needs this field"), CappedQueryCostOverrideReviewerLengthRule(max_length=120), CappedQueryCostOverrideRatioRangeRule(min=8.3, max=739.3), CappedQueryCostOverrideCodeLengthRule(max_length=120)],
    )


class CappedQueryCostOverrideStore(Protocol):
    """Keeps capped query cost overrides by code."""

    def find(self, code: str) -> CappedQueryCostOverride | None: ...

    def save(self, item: CappedQueryCostOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedQueryCostOverride]: ...


@dataclass
class MemoryCappedQueryCostOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedQueryCostOverride]
    order: list[str]

    def find(self, code: str) -> CappedQueryCostOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedQueryCostOverride) -> None:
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

    def list(self) -> list[CappedQueryCostOverride]:
        out: list[CappedQueryCostOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_query_cost_override_store() -> CappedQueryCostOverrideStore:
    return MemoryCappedQueryCostOverrideStore(items={}, order=[])


@dataclass
class CachedCappedQueryCostOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedQueryCostOverrideStore
    entries: dict[str, CappedQueryCostOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedQueryCostOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedQueryCostOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedQueryCostOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedQueryCostOverride]:
        return self.inner.list()


def new_cached_capped_query_cost_override_store(
    inner: MemoryCappedQueryCostOverrideStore,
    ttl: int,
    clock: Clock,
) -> CappedQueryCostOverrideStore:
    return CachedCappedQueryCostOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedQueryCostOverrideQuery:
    """Selects capped query cost overrides. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedQueryCostOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedQueryCostOverride]) -> list[CappedQueryCostOverride]:
        matched: list[CappedQueryCostOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_query_cost_overrides(
    store: CappedQueryCostOverrideStore,
    query: CappedQueryCostOverrideQuery,
) -> list[CappedQueryCostOverride]:
    return query.apply(store.list())


class CappedQueryCostOverrideAdjuster(Protocol):
    """One step of the capped query cost override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedQueryCostOverride, value: float) -> float: ...


@dataclass
class RoundingCappedQueryCostOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedQueryCostOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCappedQueryCostOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedQueryCostOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedQueryCostOverrideCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: CappedQueryCostOverride, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class MinimumCappedQueryCostOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedQueryCostOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCappedQueryCostOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedQueryCostOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedQueryCostOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedQueryCostOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedQueryCostOverrideEngine:
    """Runs the capped query cost override steps in order and keeps a trace of each."""

    steps: list[CappedQueryCostOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedQueryCostOverride) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedQueryCostOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_query_cost_override_engine(flags: Registry) -> CappedQueryCostOverrideEngine:
    return CappedQueryCostOverrideEngine(
        steps=[RoundingCappedQueryCostOverrideAdjuster(step=0.1), TieredCappedQueryCostOverrideAdjuster(bounds=[4035.0, 6765.0, 8925.0], rates=[0.98, 0.89, 0.92]), CappedQueryCostOverrideCapacityOffsetAdjuster(weight=0.98), MinimumCappedQueryCostOverrideAdjuster(minimum=45.4), CapCappedQueryCostOverrideAdjuster(cap=12878.0), FlaggedCappedQueryCostOverrideAdjuster(flags=flags, flag="capped-query-cost-override-primary", percent=-2.3)],
        trace=[],
        floor=2.1,
        ceiling=98275.5,
    )


@dataclass
class CappedQueryCostOverrideView:
    """How screens and exports show a capped query cost override."""

    code: str
    name: str
    capacity: str
    ratio: str
    reviewer: str
    accuracy_text: str
    status_label: str


def to_capped_query_cost_override_view(item: CappedQueryCostOverride) -> CappedQueryCostOverrideView:
    return CappedQueryCostOverrideView(
        code=item.code,
        name=truncate(item.name, 120),
        capacity=str(item.capacity),
        ratio=format(item.ratio, ".2f"),
        reviewer=item.reviewer,
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_query_cost_override_views(items: list[CappedQueryCostOverride]) -> list[CappedQueryCostOverrideView]:
    views: list[CappedQueryCostOverrideView] = []
    for item in items:
        views.append(to_capped_query_cost_override_view(item))
    return views


def sum_capped_query_cost_override_view(view: CappedQueryCostOverrideView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_ratio = float(view.ratio)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_capacity) + parsed_ratio + parsed_accuracy


@dataclass
class CappedQueryCostOverrideReport:
    """Totals of capped query cost overrides by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_query_cost_override_report(
    title: str,
    items: list[CappedQueryCostOverride],
    clock: Clock,
) -> CappedQueryCostOverrideReport:
    groups: dict[str, list[CappedQueryCostOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedQueryCostOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return CappedQueryCostOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedQueryCostOverrideCoordinator:
    """Moves capped query cost overrides through their life cycle and keeps a journal of what it did."""

    store: CappedQueryCostOverrideStore
    validator: CappedQueryCostOverrideValidator
    clock: Clock
    journal: list[str]
    engine: CappedQueryCostOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query cost override {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedQueryCostOverrideStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query cost override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedQueryCostOverrideStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped query cost override {code} not found")
        result = self.engine.price(item)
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


def new_capped_query_cost_override_coordinator(
    store: CappedQueryCostOverrideStore,
    clock: Clock,
    flags: Registry,
) -> CappedQueryCostOverrideCoordinator:
    return CappedQueryCostOverrideCoordinator(
        store=store,
        validator=default_capped_query_cost_override_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_query_cost_override_engine(flags),
    )


def merge_capped_query_cost_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_capped_query_cost_override(score: float) -> str:
    """Names the band a capped query cost override score falls in."""
    if score < 1.2:
        return "minimal"
    if score < 84.6:
        return "ok"
    return "low"
