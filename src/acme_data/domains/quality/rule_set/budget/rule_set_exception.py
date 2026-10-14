"""Rule set exceptions: the record, its stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetExceptionStatus(StrEnum):
    """Where a rule set exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RuleSetException:
    """A rule set exception as the rule set team keeps it."""

    code: str
    label: str
    visible: bool
    null_ratio: float
    retries: int
    status: RuleSetExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RuleSetExceptionStatus) -> bool:
        match self.status:
            case RuleSetExceptionStatus.DRAFT:
                match next_:
                    case RuleSetExceptionStatus.PENDING:
                        return True
                return False
            case RuleSetExceptionStatus.PENDING:
                match next_:
                    case RuleSetExceptionStatus.CLOSED:
                        return True
                return False
            case RuleSetExceptionStatus.ACTIVE:
                match next_:
                    case RuleSetExceptionStatus.SUSPENDED | RuleSetExceptionStatus.CLOSED:
                        return True
                return False
            case RuleSetExceptionStatus.SUSPENDED:
                return next_ == RuleSetExceptionStatus.CLOSED
        return False

    def move_to(self, next_: RuleSetExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(self.null_ratio - float(self.retries), 2)

    def copy(self) -> RuleSetException:
        return RuleSetException(
            code=self.code,
            label=self.label,
            visible=self.visible,
            null_ratio=self.null_ratio,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_exception(code: str, label: str) -> RuleSetException:
    """Starts a rule set exception in status draft."""
    return RuleSetException(
        code=code,
        label=label,
        visible=False,
        null_ratio=0.0,
        retries=0,
        status=RuleSetExceptionStatus.DRAFT,
    )


class RuleSetExceptionStore(Protocol):
    """Keeps rule set exceptions by code."""

    def find(self, code: str) -> RuleSetException | None: ...

    def save(self, item: RuleSetException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetException]: ...


@dataclass
class MemoryRuleSetExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetException]
    order: list[str]

    def find(self, code: str) -> RuleSetException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetException) -> None:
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

    def list(self) -> list[RuleSetException]:
        out: list[RuleSetException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_exception_store() -> RuleSetExceptionStore:
    return MemoryRuleSetExceptionStore(items={}, order=[])


@dataclass
class CachedRuleSetExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetExceptionStore
    entries: dict[str, RuleSetException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetException]:
        return self.inner.list()


def new_cached_rule_set_exception_store(
    inner: MemoryRuleSetExceptionStore,
    ttl: int,
    clock: Clock,
) -> RuleSetExceptionStore:
    return CachedRuleSetExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetExceptionQuery:
    """Selects rule set exceptions. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetException]) -> list[RuleSetException]:
        matched: list[RuleSetException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_exceptions(store: RuleSetExceptionStore, query: RuleSetExceptionQuery) -> list[RuleSetException]:
    return query.apply(store.list())


class RuleSetExceptionModifier(Protocol):
    """One step of the rule set exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetException, value: float) -> float: ...


@dataclass
class RuleSetExceptionRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: RuleSetException, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class MinimumRuleSetExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRuleSetExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRuleSetExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRuleSetExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RuleSetException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RuleSetExceptionEngine:
    """Runs the rule set exception steps in order and keeps a trace of each."""

    steps: list[RuleSetExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RuleSetException) -> float:
        current = item.adjusted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rule_set_exception_engine() -> RuleSetExceptionEngine:
    return RuleSetExceptionEngine(
        steps=[RuleSetExceptionRetriesOffsetAdjuster(weight=0.44), MinimumRuleSetExceptionAdjuster(minimum=33.3), RoundingRuleSetExceptionAdjuster(step=0.5), PercentRuleSetExceptionAdjuster(percent=7.5), LabelRuleSetExceptionAdjuster(factors={"south": 1.3})],
        trace=[],
        floor=0.3,
        ceiling=36544.2,
    )


@dataclass
class RuleSetExceptionReport:
    """Totals of rule set exceptions by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_rule_set_exception_report(
    title: str,
    items: list[RuleSetException],
    clock: Clock,
) -> RuleSetExceptionReport:
    groups: dict[str, list[RuleSetException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return RuleSetExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rule_set_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_rule_set_exception(score: float) -> str:
    """Names the band a rule set exception score falls in."""
    if score < 19.7:
        return "critical"
    if score < 51.3:
        return "low"
    if score < 82.5:
        return "ok"
    if score < 91.4:
        return "medium"
    return "elevated"
