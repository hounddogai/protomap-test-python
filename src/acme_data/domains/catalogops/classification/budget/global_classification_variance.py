"""Global classification variances: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.ledger.manual_classification_milestone import (
    manual_classification_milestone_weight,
)
from acme_data.domains.catalogops.classification.ledger.regional_classification_ledger import (
    RegionalClassificationLedger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalClassificationVarianceStatus(StrEnum):
    """Where a global classification variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalClassificationVariance:
    """A global classification variance as the classification team keeps it."""

    code: str
    name: str
    ceiling: float
    watermark: int
    accuracy: float
    grace_days: int
    bytes_scanned: int
    phone: str
    created_at: int
    starts_at: int
    locale: str
    status: GlobalClassificationVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalClassificationVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalClassificationVarianceStatus) -> bool:
        match self.status:
            case GlobalClassificationVarianceStatus.OPEN:
                match next_:
                    case GlobalClassificationVarianceStatus.RESOLVED:
                        return True
                return False
            case GlobalClassificationVarianceStatus.IN_REVIEW:
                return next_ == GlobalClassificationVarianceStatus.REOPENED
            case GlobalClassificationVarianceStatus.RESOLVED:
                return next_ == GlobalClassificationVarianceStatus.REOPENED or next_ == GlobalClassificationVarianceStatus.ARCHIVED
            case GlobalClassificationVarianceStatus.REOPENED:
                return next_ == GlobalClassificationVarianceStatus.ARCHIVED
        return False

    def move_to(self, next_: GlobalClassificationVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global classification variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'global classification variance'} {self.code}"

    def projected_value(self) -> float:
        return round(self.ceiling * self.accuracy, 2)

    def copy(self) -> GlobalClassificationVariance:
        return GlobalClassificationVariance(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            watermark=self.watermark,
            accuracy=self.accuracy,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            phone=self.phone,
            created_at=self.created_at,
            starts_at=self.starts_at,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_classification_variance(code: str, name: str) -> GlobalClassificationVariance:
    """Starts a global classification variance in status open."""
    return GlobalClassificationVariance(
        code=code,
        name=name,
        ceiling=0.0,
        watermark=0,
        accuracy=0.0,
        grace_days=0,
        bytes_scanned=0,
        phone="",
        created_at=0,
        starts_at=0,
        locale="",
        status=GlobalClassificationVarianceStatus.OPEN,
    )


class GlobalClassificationVarianceRule(Protocol):
    """A rule a global classification variance must pass. Check returns its problems, or none."""

    def check(self, item: GlobalClassificationVariance) -> list[str]: ...


@dataclass
class GlobalClassificationVarianceNameLengthRule:
    max_length: int

    def check(self, item: GlobalClassificationVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalClassificationVarianceCodeLengthRule:
    max_length: int

    def check(self, item: GlobalClassificationVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalClassificationVarianceWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: GlobalClassificationVariance) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalClassificationVarianceValidator:
    """Runs every rule of a global classification variance."""

    rules: list[GlobalClassificationVarianceRule]

    def validate(self, item: GlobalClassificationVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalClassificationVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalClassificationVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_classification_variance_validator() -> GlobalClassificationVarianceValidator:
    return GlobalClassificationVarianceValidator(
        rules=[GlobalClassificationVarianceNameLengthRule(max_length=3600), GlobalClassificationVarianceCodeLengthRule(max_length=80), GlobalClassificationVarianceWatermarkRangeRule(min=32, max=86400)],
    )


class GlobalClassificationVarianceStore(Protocol):
    """Keeps global classification variances by code."""

    def find(self, code: str) -> GlobalClassificationVariance | None: ...

    def save(self, item: GlobalClassificationVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalClassificationVariance]: ...


@dataclass
class MemoryGlobalClassificationVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalClassificationVariance]
    order: list[str]

    def find(self, code: str) -> GlobalClassificationVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalClassificationVariance) -> None:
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

    def list(self) -> list[GlobalClassificationVariance]:
        out: list[GlobalClassificationVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_classification_variance_store() -> GlobalClassificationVarianceStore:
    return MemoryGlobalClassificationVarianceStore(items={}, order=[])


@dataclass
class CachedGlobalClassificationVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalClassificationVarianceStore
    entries: dict[str, GlobalClassificationVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalClassificationVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalClassificationVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalClassificationVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalClassificationVariance]:
        return self.inner.list()


def new_cached_global_classification_variance_store(
    inner: MemoryGlobalClassificationVarianceStore,
    ttl: int,
    clock: Clock,
) -> GlobalClassificationVarianceStore:
    return CachedGlobalClassificationVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalClassificationVarianceQuery:
    """Selects global classification variances. Empty fields match all."""

    locale: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalClassificationVariance) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalClassificationVariance]) -> list[GlobalClassificationVariance]:
        matched: list[GlobalClassificationVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_classification_variances(
    store: GlobalClassificationVarianceStore,
    query: GlobalClassificationVarianceQuery,
) -> list[GlobalClassificationVariance]:
    return query.apply(store.list())


class GlobalClassificationVarianceFactor(Protocol):
    """One step of the global classification variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalClassificationVariance, value: float) -> float: ...


@dataclass
class MinimumGlobalClassificationVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalClassificationVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalClassificationVarianceGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: GlobalClassificationVariance, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class FlaggedGlobalClassificationVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalClassificationVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalClassificationVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalClassificationVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleGlobalClassificationVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: GlobalClassificationVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingGlobalClassificationVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalClassificationVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalClassificationVarianceEngine:
    """Runs the global classification variance steps in order and keeps a trace of each."""

    steps: list[GlobalClassificationVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalClassificationVariance) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[GlobalClassificationVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_classification_variance_engine(flags: Registry) -> GlobalClassificationVarianceEngine:
    return GlobalClassificationVarianceEngine(
        steps=[MinimumGlobalClassificationVarianceAdjuster(minimum=42.9), GlobalClassificationVarianceGraceDaysOffsetAdjuster(weight=0.92), FlaggedGlobalClassificationVarianceAdjuster(flags=flags, flag="global-classification-variance-global", percent=9.2), CapGlobalClassificationVarianceAdjuster(cap=39682.0), LocaleGlobalClassificationVarianceAdjuster(factors={"south": 0.87, "central": 1.0}), RoundingGlobalClassificationVarianceAdjuster(step=1.0)],
        trace=[],
        floor=2.6,
        ceiling=28002.1,
    )


@dataclass
class GlobalClassificationVarianceView:
    """How screens and exports show a global classification variance."""

    code: str
    name: str
    ceiling_text: str
    watermark_text: str
    accuracy_text: str
    grace_days_text: str
    bytes_scanned: str
    phone: str
    created_at_text: str
    starts_at_text: str
    locale: str
    status_label: str


def to_global_classification_variance_view(item: GlobalClassificationVariance) -> GlobalClassificationVarianceView:
    return GlobalClassificationVarianceView(
        code=item.code,
        name=item.name,
        ceiling_text=format(item.ceiling, ".2f"),
        watermark_text=str(item.watermark),
        accuracy_text=format(item.accuracy, ".2f"),
        grace_days_text=str(item.grace_days),
        bytes_scanned=str(item.bytes_scanned),
        phone=item.phone,
        created_at_text=str(item.created_at),
        starts_at_text=str(item.starts_at),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_global_classification_variance_views(
    items: list[GlobalClassificationVariance],
) -> list[GlobalClassificationVarianceView]:
    views: list[GlobalClassificationVarianceView] = []
    for item in items:
        views.append(to_global_classification_variance_view(item))
    return views


def sum_global_classification_variance_view(view: GlobalClassificationVarianceView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_watermark = int(view.watermark_text)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_ceiling + float(parsed_watermark) + parsed_accuracy


@dataclass
class GlobalClassificationVarianceReport:
    """Totals of global classification variances by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_global_classification_variance_report(
    title: str,
    items: list[GlobalClassificationVariance],
    clock: Clock,
) -> GlobalClassificationVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalClassificationVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalClassificationVarianceDesk:
    """Moves global classification variances through their life cycle and keeps a journal of what it did."""

    store: GlobalClassificationVarianceStore
    validator: GlobalClassificationVarianceValidator
    clock: Clock
    journal: list[str]
    engine: GlobalClassificationVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalClassificationVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalClassificationVarianceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification variance {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_classification_variance_desk(
    store: GlobalClassificationVarianceStore,
    clock: Clock,
    flags: Registry,
) -> GlobalClassificationVarianceDesk:
    return GlobalClassificationVarianceDesk(
        store=store,
        validator=default_global_classification_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_global_classification_variance_engine(flags),
    )


def probe_global_classification_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-classification-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_classification_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_classification_ledgers_for_variance(
    items: list[RegionalClassificationLedger],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_global_classification_variances_from_ledger(
    items: list[RegionalClassificationLedger],
) -> list[GlobalClassificationVariance]:
    out: list[GlobalClassificationVariance] = []
    for item in items:
        derived = new_global_classification_variance(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_global_classification_variance(item: GlobalClassificationVariance) -> float:
    return manual_classification_milestone_weight(1, True)
