"""Batched domain agreements: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedDomainAgreementStatus(StrEnum):
    """Where a batched domain agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BatchedDomainAgreement:
    """One batched domain agreement, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    retries: int
    description: str
    maximum: float
    sample_rate: float
    status: BatchedDomainAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedDomainAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BatchedDomainAgreementStatus) -> bool:
        match self.status:
            case BatchedDomainAgreementStatus.PLANNED:
                match next_:
                    case BatchedDomainAgreementStatus.COMPLETED:
                        return True
                return False
            case BatchedDomainAgreementStatus.SCHEDULED:
                match next_:
                    case BatchedDomainAgreementStatus.IN_PROGRESS:
                        return True
                return False
            case BatchedDomainAgreementStatus.IN_PROGRESS:
                match next_:
                    case BatchedDomainAgreementStatus.COMPLETED | BatchedDomainAgreementStatus.CANCELLED:
                        return True
                return False
            case BatchedDomainAgreementStatus.COMPLETED:
                return next_ == BatchedDomainAgreementStatus.CANCELLED
        return False

    def move_to(self, next_: BatchedDomainAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched domain agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(self.sample_rate + float(self.retries), 2)

    def copy(self) -> BatchedDomainAgreement:
        return BatchedDomainAgreement(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            retries=self.retries,
            description=self.description,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_domain_agreement(code: str, name: str) -> BatchedDomainAgreement:
    """Starts a batched domain agreement in status planned."""
    return BatchedDomainAgreement(
        code=code,
        name=name,
        pinned=False,
        retries=0,
        description="",
        maximum=0.0,
        sample_rate=0.0,
        status=BatchedDomainAgreementStatus.PLANNED,
    )


class BatchedDomainAgreementRule(Protocol):
    """A rule a batched domain agreement must pass. Check returns its problems, or none."""

    def check(self, item: BatchedDomainAgreement) -> list[str]: ...


@dataclass
class BatchedDomainAgreementRequiredNameRule:
    message: str

    def check(self, item: BatchedDomainAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedDomainAgreementCodePrefixRule:
    prefix: str

    def check(self, item: BatchedDomainAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedDomainAgreementPinnedGuardRule:
    limit: int

    def check(self, item: BatchedDomainAgreement) -> list[str]:
        if item.pinned and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while pinned"]
        return []


@dataclass
class BatchedDomainAgreementSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedDomainAgreement) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class BatchedDomainAgreementCodeLengthRule:
    max_length: int

    def check(self, item: BatchedDomainAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedDomainAgreementValidator:
    """Runs every rule of a batched domain agreement."""

    rules: list[BatchedDomainAgreementRule]

    def validate(self, item: BatchedDomainAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedDomainAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedDomainAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_domain_agreement_validator() -> BatchedDomainAgreementValidator:
    return BatchedDomainAgreementValidator(
        rules=[BatchedDomainAgreementRequiredNameRule(message="batched domain agreement needs this field"), BatchedDomainAgreementCodePrefixRule(prefix="ACM"), BatchedDomainAgreementPinnedGuardRule(limit=86400), BatchedDomainAgreementSampleRateRangeRule(min=7.7, max=3157.3), BatchedDomainAgreementCodeLengthRule(max_length=64)],
    )


class BatchedDomainAgreementStore(Protocol):
    """Keeps batched domain agreements by code."""

    def find(self, code: str) -> BatchedDomainAgreement | None: ...

    def save(self, item: BatchedDomainAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedDomainAgreement]: ...


@dataclass
class MemoryBatchedDomainAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedDomainAgreement]
    order: list[str]

    def find(self, code: str) -> BatchedDomainAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedDomainAgreement) -> None:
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

    def list(self) -> list[BatchedDomainAgreement]:
        out: list[BatchedDomainAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_domain_agreement_store() -> BatchedDomainAgreementStore:
    return MemoryBatchedDomainAgreementStore(items={}, order=[])


@dataclass
class CachedBatchedDomainAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedDomainAgreementStore
    entries: dict[str, BatchedDomainAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedDomainAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedDomainAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedDomainAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedDomainAgreement]:
        return self.inner.list()


def new_cached_batched_domain_agreement_store(
    inner: MemoryBatchedDomainAgreementStore,
    ttl: int,
    clock: Clock,
) -> BatchedDomainAgreementStore:
    return CachedBatchedDomainAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedDomainAgreementQuery:
    """Selects batched domain agreements. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedDomainAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedDomainAgreement]) -> list[BatchedDomainAgreement]:
        matched: list[BatchedDomainAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_domain_agreements(
    store: BatchedDomainAgreementStore,
    query: BatchedDomainAgreementQuery,
) -> list[BatchedDomainAgreement]:
    return query.apply(store.list())


class BatchedDomainAgreementAdjuster(Protocol):
    """One step of the batched domain agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedDomainAgreement, value: float) -> float: ...


@dataclass
class PercentBatchedDomainAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedDomainAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameBatchedDomainAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedDomainAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBatchedDomainAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedDomainAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedDomainAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedDomainAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedDomainAgreementSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: BatchedDomainAgreement, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class BatchedDomainAgreementEngine:
    """Runs the batched domain agreement steps in order and keeps a trace of each."""

    steps: list[BatchedDomainAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedDomainAgreement) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[BatchedDomainAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_domain_agreement_engine() -> BatchedDomainAgreementEngine:
    return BatchedDomainAgreementEngine(
        steps=[PercentBatchedDomainAgreementAdjuster(percent=24.0), NameBatchedDomainAgreementAdjuster(factors={"retail": 0.94, "north": 1.14}), TieredBatchedDomainAgreementAdjuster(bounds=[155.0, 237.0], rates=[1.07, 1.04]), MinimumBatchedDomainAgreementAdjuster(minimum=25.4), BatchedDomainAgreementSampleRateOffsetAdjuster(weight=1.38)],
        trace=[],
        floor=3.3,
        ceiling=40190.2,
    )


@dataclass
class BatchedDomainAgreementView:
    """How screens and exports show a batched domain agreement."""

    code_text: str
    name_text: str
    pinned: str
    retries_text: str
    description_text: str
    maximum: str
    sample_rate: str
    status_label: str


def to_batched_domain_agreement_view(item: BatchedDomainAgreement) -> BatchedDomainAgreementView:
    return BatchedDomainAgreementView(
        code_text=item.code,
        name_text=truncate(item.name, 120),
        pinned=f"{item.pinned}",
        retries_text=str(item.retries),
        description_text=item.description,
        maximum=format(item.maximum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_domain_agreement_views(items: list[BatchedDomainAgreement]) -> list[BatchedDomainAgreementView]:
    views: list[BatchedDomainAgreementView] = []
    for item in items:
        views.append(to_batched_domain_agreement_view(item))
    return views


def sum_batched_domain_agreement_view(view: BatchedDomainAgreementView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_maximum = float(view.maximum)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_retries) + parsed_maximum + parsed_sample_rate


@dataclass
class BatchedDomainAgreementReport:
    """Totals of batched domain agreements by name."""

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


def build_batched_domain_agreement_report(
    title: str,
    items: list[BatchedDomainAgreement],
    clock: Clock,
) -> BatchedDomainAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedDomainAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_domain_agreement(score: float) -> str:
    """Names the band a batched domain agreement score falls in."""
    if score < 63.2:
        return "high"
    if score < 68.1:
        return "minimal"
    if score < 75.7:
        return "medium"
    if score < 80.4:
        return "ok"
    return "critical"


def normalize_batched_domain_agreement_code(code: str) -> str:
    """Puts a batched domain agreement code in its canonical BDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BDA-"):
        return clean
    return f"BDA-{clean.replace(' ', '-')}"


def batched_domain_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
