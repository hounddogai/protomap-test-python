"""Warehouse credit summaries: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WarehouseCreditSummaryStatus(StrEnum):
    """Where a warehouse credit summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WarehouseCreditSummary:
    """A warehouse credit summary as the warehouse credit team keeps it."""

    code: str
    label: str
    locale: str
    attempts: int
    accuracy: float
    grace_days: int
    status: WarehouseCreditSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditSummaryStatus) -> bool:
        match self.status:
            case WarehouseCreditSummaryStatus.PROPOSED:
                match next_:
                    case WarehouseCreditSummaryStatus.REJECTED:
                        return True
                return False
            case WarehouseCreditSummaryStatus.APPROVED:
                return next_ == WarehouseCreditSummaryStatus.REJECTED or next_ == WarehouseCreditSummaryStatus.WITHDRAWN
            case WarehouseCreditSummaryStatus.REJECTED:
                match next_:
                    case WarehouseCreditSummaryStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WarehouseCreditSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(self.accuracy - float(self.grace_days), 2)

    def copy(self) -> WarehouseCreditSummary:
        return WarehouseCreditSummary(
            code=self.code,
            label=self.label,
            locale=self.locale,
            attempts=self.attempts,
            accuracy=self.accuracy,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_warehouse_credit_summary(code: str, label: str) -> WarehouseCreditSummary:
    """Starts a warehouse credit summary in status proposed."""
    return WarehouseCreditSummary(
        code=code,
        label=label,
        locale="",
        attempts=0,
        accuracy=0.0,
        grace_days=0,
        status=WarehouseCreditSummaryStatus.PROPOSED,
    )


class WarehouseCreditSummaryRule(Protocol):
    """A rule a warehouse credit summary must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditSummary) -> list[str]: ...


@dataclass
class WarehouseCreditSummaryAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditSummary) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditSummaryRequiredLabelRule:
    message: str

    def check(self, item: WarehouseCreditSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditSummaryGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditSummary) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditSummaryValidator:
    """Runs every rule of a warehouse credit summary."""

    rules: list[WarehouseCreditSummaryRule]

    def validate(self, item: WarehouseCreditSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_summary_validator() -> WarehouseCreditSummaryValidator:
    return WarehouseCreditSummaryValidator(
        rules=[WarehouseCreditSummaryAccuracyRangeRule(min=3.5, max=2345.9), WarehouseCreditSummaryRequiredLabelRule(message="warehouse credit summary needs this field"), WarehouseCreditSummaryGraceDaysRangeRule(min=64, max=80)],
    )


class WarehouseCreditSummaryStore(Protocol):
    """Keeps warehouse credit summaries by code."""

    def find(self, code: str) -> WarehouseCreditSummary | None: ...

    def save(self, item: WarehouseCreditSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditSummary]: ...


@dataclass
class MemoryWarehouseCreditSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditSummary]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditSummary) -> None:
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

    def list(self) -> list[WarehouseCreditSummary]:
        out: list[WarehouseCreditSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_summary_store() -> WarehouseCreditSummaryStore:
    return MemoryWarehouseCreditSummaryStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditSummaryStore
    entries: dict[str, WarehouseCreditSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditSummary]:
        return self.inner.list()


def new_cached_warehouse_credit_summary_store(
    inner: MemoryWarehouseCreditSummaryStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditSummaryStore:
    return CachedWarehouseCreditSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditSummaryQuery:
    """Selects warehouse credit summaries. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditSummary) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditSummary]) -> list[WarehouseCreditSummary]:
        matched: list[WarehouseCreditSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_summaries(
    store: WarehouseCreditSummaryStore,
    query: WarehouseCreditSummaryQuery,
) -> list[WarehouseCreditSummary]:
    return query.apply(store.list())


class WarehouseCreditSummaryModifier(Protocol):
    """One step of the warehouse credit summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditSummary, value: float) -> float: ...


@dataclass
class RoundingWarehouseCreditSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleWarehouseCreditSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: WarehouseCreditSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentWarehouseCreditSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditSummaryAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: WarehouseCreditSummary, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class FlaggedWarehouseCreditSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditSummaryEngine:
    """Runs the warehouse credit summary steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditSummary) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[WarehouseCreditSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_summary_engine(flags: Registry) -> WarehouseCreditSummaryEngine:
    return WarehouseCreditSummaryEngine(
        steps=[RoundingWarehouseCreditSummaryAdjuster(step=1.0), LocaleWarehouseCreditSummaryAdjuster(factors={"central": 1.36, "retail": 1.26}), PercentWarehouseCreditSummaryAdjuster(percent=-22.2), WarehouseCreditSummaryAttemptsOffsetAdjuster(weight=0.89), FlaggedWarehouseCreditSummaryAdjuster(flags=flags, flag="warehouse-credit-summary-scheduled", percent=8.9)],
        trace=[],
        floor=2.0,
        ceiling=50626.2,
    )


@dataclass
class WarehouseCreditSummaryView:
    """How screens and exports show a warehouse credit summary."""

    code_text: str
    label_text: str
    locale: str
    attempts: str
    accuracy: str
    grace_days_text: str
    status_label: str


def to_warehouse_credit_summary_view(item: WarehouseCreditSummary) -> WarehouseCreditSummaryView:
    return WarehouseCreditSummaryView(
        code_text=item.code,
        label_text=truncate(item.label, 40),
        locale=item.locale,
        attempts=str(item.attempts),
        accuracy=format(item.accuracy, ".2f"),
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_summary_views(items: list[WarehouseCreditSummary]) -> list[WarehouseCreditSummaryView]:
    views: list[WarehouseCreditSummaryView] = []
    for item in items:
        views.append(to_warehouse_credit_summary_view(item))
    return views


def sum_warehouse_credit_summary_view(view: WarehouseCreditSummaryView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_accuracy = float(view.accuracy)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_attempts) + parsed_accuracy + float(parsed_grace_days)


def merge_warehouse_credit_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def warehouse_credit_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_warehouse_credit_summary_code(code: str) -> str:
    """Puts a warehouse credit summary code in its canonical WCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCS-"):
        return clean
    return f"WCS-{clean.replace(' ', '-')}"


def probe_warehouse_credit_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
