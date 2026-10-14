"""Lenient glossary term estimates: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientGlossaryTermEstimateStatus(StrEnum):
    """Where a lenient glossary term estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientGlossaryTermEstimate:
    """The record of a lenient glossary term estimate and its current status."""

    code: str
    label: str
    priority: int
    country: str
    null_ratio: float
    ratio: float
    ends_at: int
    updated_at: int
    discount: float
    capacity: int
    status: LenientGlossaryTermEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGlossaryTermEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientGlossaryTermEstimateStatus) -> bool:
        match self.status:
            case LenientGlossaryTermEstimateStatus.PLANNED:
                return next_ == LenientGlossaryTermEstimateStatus.SCHEDULED or next_ == LenientGlossaryTermEstimateStatus.COMPLETED
            case LenientGlossaryTermEstimateStatus.SCHEDULED:
                return next_ == LenientGlossaryTermEstimateStatus.IN_PROGRESS or next_ == LenientGlossaryTermEstimateStatus.COMPLETED
            case LenientGlossaryTermEstimateStatus.IN_PROGRESS:
                return next_ == LenientGlossaryTermEstimateStatus.COMPLETED or next_ == LenientGlossaryTermEstimateStatus.CANCELLED
            case LenientGlossaryTermEstimateStatus.COMPLETED:
                match next_:
                    case LenientGlossaryTermEstimateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientGlossaryTermEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient glossary term estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(self.null_ratio - float(self.ends_at), 2)

    def copy(self) -> LenientGlossaryTermEstimate:
        return LenientGlossaryTermEstimate(
            code=self.code,
            label=self.label,
            priority=self.priority,
            country=self.country,
            null_ratio=self.null_ratio,
            ratio=self.ratio,
            ends_at=self.ends_at,
            updated_at=self.updated_at,
            discount=self.discount,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_glossary_term_estimate(code: str, label: str) -> LenientGlossaryTermEstimate:
    """Starts a lenient glossary term estimate in status planned."""
    return LenientGlossaryTermEstimate(
        code=code,
        label=label,
        priority=0,
        country="",
        null_ratio=0.0,
        ratio=0.0,
        ends_at=0,
        updated_at=0,
        discount=0.0,
        capacity=0,
        status=LenientGlossaryTermEstimateStatus.PLANNED,
    )


class LenientGlossaryTermEstimateRule(Protocol):
    """A rule a lenient glossary term estimate must pass. Check returns its problems, or none."""

    def check(self, item: LenientGlossaryTermEstimate) -> list[str]: ...


@dataclass
class LenientGlossaryTermEstimateEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientGlossaryTermEstimate) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class LenientGlossaryTermEstimateLabelLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermEstimateCountryLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermEstimate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermEstimateAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LenientGlossaryTermEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class LenientGlossaryTermEstimateCodeLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermEstimateValidator:
    """Runs every rule of a lenient glossary term estimate."""

    rules: list[LenientGlossaryTermEstimateRule]

    def validate(self, item: LenientGlossaryTermEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientGlossaryTermEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGlossaryTermEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_glossary_term_estimate_validator() -> LenientGlossaryTermEstimateValidator:
    return LenientGlossaryTermEstimateValidator(
        rules=[LenientGlossaryTermEstimateEndsAtRangeRule(min=1000, max=3600), LenientGlossaryTermEstimateLabelLengthRule(max_length=86400), LenientGlossaryTermEstimateCountryLengthRule(max_length=16), LenientGlossaryTermEstimateAllowedLabelRule(allowed=["batched", "tiered", "rolling"]), LenientGlossaryTermEstimateCodeLengthRule(max_length=80)],
    )


class LenientGlossaryTermEstimateStore(Protocol):
    """Keeps lenient glossary term estimates by code."""

    def find(self, code: str) -> LenientGlossaryTermEstimate | None: ...

    def save(self, item: LenientGlossaryTermEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGlossaryTermEstimate]: ...


@dataclass
class MemoryLenientGlossaryTermEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGlossaryTermEstimate]
    order: list[str]

    def find(self, code: str) -> LenientGlossaryTermEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGlossaryTermEstimate) -> None:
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

    def list(self) -> list[LenientGlossaryTermEstimate]:
        out: list[LenientGlossaryTermEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_glossary_term_estimate_store() -> LenientGlossaryTermEstimateStore:
    return MemoryLenientGlossaryTermEstimateStore(items={}, order=[])


@dataclass
class CachedLenientGlossaryTermEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGlossaryTermEstimateStore
    entries: dict[str, LenientGlossaryTermEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGlossaryTermEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGlossaryTermEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGlossaryTermEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGlossaryTermEstimate]:
        return self.inner.list()


def new_cached_lenient_glossary_term_estimate_store(
    inner: MemoryLenientGlossaryTermEstimateStore,
    ttl: int,
    clock: Clock,
) -> LenientGlossaryTermEstimateStore:
    return CachedLenientGlossaryTermEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGlossaryTermEstimateQuery:
    """Selects lenient glossary term estimates. Empty fields match all."""

    country: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGlossaryTermEstimate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGlossaryTermEstimate]) -> list[LenientGlossaryTermEstimate]:
        matched: list[LenientGlossaryTermEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_glossary_term_estimates(
    store: LenientGlossaryTermEstimateStore,
    query: LenientGlossaryTermEstimateQuery,
) -> list[LenientGlossaryTermEstimate]:
    return query.apply(store.list())


class LenientGlossaryTermEstimateStep(Protocol):
    """One step of the lenient glossary term estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientGlossaryTermEstimate, value: float) -> float: ...


@dataclass
class FlaggedLenientGlossaryTermEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientGlossaryTermEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLenientGlossaryTermEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientGlossaryTermEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryLenientGlossaryTermEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LenientGlossaryTermEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientGlossaryTermEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientGlossaryTermEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientGlossaryTermEstimateEngine:
    """Runs the lenient glossary term estimate steps in order and keeps a trace of each."""

    steps: list[LenientGlossaryTermEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientGlossaryTermEstimate) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[LenientGlossaryTermEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_glossary_term_estimate_engine(flags: Registry) -> LenientGlossaryTermEstimateEngine:
    return LenientGlossaryTermEstimateEngine(
        steps=[FlaggedLenientGlossaryTermEstimateAdjuster(flags=flags, flag="lenient-glossary-term-estimate-pending", percent=5.6), PercentLenientGlossaryTermEstimateAdjuster(percent=0.8), CountryLenientGlossaryTermEstimateAdjuster(factors={"south": 0.74, "central": 0.86, "online": 1.17}), RoundingLenientGlossaryTermEstimateAdjuster(step=1.0)],
        trace=[],
        floor=1.9,
        ceiling=77742.8,
    )


@dataclass
class LenientGlossaryTermEstimateView:
    """How screens and exports show a lenient glossary term estimate."""

    code: str
    label: str
    priority: str
    country: str
    null_ratio: str
    ratio_text: str
    ends_at: str
    updated_at_text: str
    discount_text: str
    capacity: str
    status_label: str


def to_lenient_glossary_term_estimate_view(item: LenientGlossaryTermEstimate) -> LenientGlossaryTermEstimateView:
    return LenientGlossaryTermEstimateView(
        code=item.code,
        label=truncate(item.label, 120),
        priority=str(item.priority),
        country=item.country,
        null_ratio=format(item.null_ratio, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        ends_at=str(item.ends_at),
        updated_at_text=str(item.updated_at),
        discount_text=format(item.discount, ".2f"),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_glossary_term_estimate_views(
    items: list[LenientGlossaryTermEstimate],
) -> list[LenientGlossaryTermEstimateView]:
    views: list[LenientGlossaryTermEstimateView] = []
    for item in items:
        views.append(to_lenient_glossary_term_estimate_view(item))
    return views


def sum_lenient_glossary_term_estimate_view(view: LenientGlossaryTermEstimateView) -> float:
    parsed_priority = int(view.priority)
    parsed_null_ratio = float(view.null_ratio)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_priority) + parsed_null_ratio + parsed_ratio


@dataclass
class LenientGlossaryTermEstimateReport:
    """Totals of lenient glossary term estimates by country."""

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


def build_lenient_glossary_term_estimate_report(
    title: str,
    items: list[LenientGlossaryTermEstimate],
    clock: Clock,
) -> LenientGlossaryTermEstimateReport:
    groups: dict[str, list[LenientGlossaryTermEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientGlossaryTermEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return LenientGlossaryTermEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientGlossaryTermEstimateService:
    """Moves lenient glossary term estimates through their life cycle and keeps a journal of what it did."""

    store: LenientGlossaryTermEstimateStore
    validator: LenientGlossaryTermEstimateValidator
    clock: Clock
    journal: list[str]
    engine: LenientGlossaryTermEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientGlossaryTermEstimateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientGlossaryTermEstimateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term estimate {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_glossary_term_estimate_service(
    store: LenientGlossaryTermEstimateStore,
    clock: Clock,
    flags: Registry,
) -> LenientGlossaryTermEstimateService:
    return LenientGlossaryTermEstimateService(
        store=store,
        validator=default_lenient_glossary_term_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_glossary_term_estimate_engine(flags),
    )


def merge_lenient_glossary_term_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_glossary_term_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_glossary_term_estimate(score: float) -> str:
    """Names the band a lenient glossary term estimate score falls in."""
    if score < 19.3:
        return "minimal"
    if score < 21.9:
        return "elevated"
    if score < 23.4:
        return "medium"
    if score < 93.7:
        return "critical"
    return "low"
