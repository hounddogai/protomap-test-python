"""Batched variant agreements: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedVariantAgreementStatus(StrEnum):
    """Where a batched variant agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedVariantAgreement:
    """A batched variant agreement as the variant team keeps it."""

    code: str
    label: str
    channel: str
    floor_value: float
    limit: int
    timezone: str
    revision: int
    batch_size: int
    status: BatchedVariantAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedVariantAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedVariantAgreementStatus) -> bool:
        match self.status:
            case BatchedVariantAgreementStatus.PROPOSED:
                return next_ == BatchedVariantAgreementStatus.APPROVED or next_ == BatchedVariantAgreementStatus.REJECTED
            case BatchedVariantAgreementStatus.APPROVED:
                return next_ == BatchedVariantAgreementStatus.WITHDRAWN
            case BatchedVariantAgreementStatus.REJECTED:
                return next_ == BatchedVariantAgreementStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedVariantAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched variant agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.batch_size) * float(self.limit), 2)

    def copy(self) -> BatchedVariantAgreement:
        return BatchedVariantAgreement(
            code=self.code,
            label=self.label,
            channel=self.channel,
            floor_value=self.floor_value,
            limit=self.limit,
            timezone=self.timezone,
            revision=self.revision,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_variant_agreement(code: str, label: str) -> BatchedVariantAgreement:
    """Starts a batched variant agreement in status proposed."""
    return BatchedVariantAgreement(
        code=code,
        label=label,
        channel="",
        floor_value=0.0,
        limit=0,
        timezone="",
        revision=0,
        batch_size=0,
        status=BatchedVariantAgreementStatus.PROPOSED,
    )


class BatchedVariantAgreementRule(Protocol):
    """A rule a batched variant agreement must pass. Check returns its problems, or none."""

    def check(self, item: BatchedVariantAgreement) -> list[str]: ...


@dataclass
class BatchedVariantAgreementAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: BatchedVariantAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is inconsistent"]
        return []


@dataclass
class BatchedVariantAgreementCodeLengthRule:
    max_length: int

    def check(self, item: BatchedVariantAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedVariantAgreementLabelLengthRule:
    max_length: int

    def check(self, item: BatchedVariantAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedVariantAgreementRequiredTimezoneRule:
    message: str

    def check(self, item: BatchedVariantAgreement) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedVariantAgreementLimitRangeRule:
    min: int
    max: int

    def check(self, item: BatchedVariantAgreement) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class BatchedVariantAgreementValidator:
    """Runs every rule of a batched variant agreement."""

    rules: list[BatchedVariantAgreementRule]

    def validate(self, item: BatchedVariantAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedVariantAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedVariantAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_variant_agreement_validator() -> BatchedVariantAgreementValidator:
    return BatchedVariantAgreementValidator(
        rules=[BatchedVariantAgreementAllowedTimezoneRule(allowed=[]), BatchedVariantAgreementCodeLengthRule(max_length=86400), BatchedVariantAgreementLabelLengthRule(max_length=16), BatchedVariantAgreementRequiredTimezoneRule(message="batched variant agreement needs this field"), BatchedVariantAgreementLimitRangeRule(min=80, max=80)],
    )


class BatchedVariantAgreementStore(Protocol):
    """Keeps batched variant agreements by code."""

    def find(self, code: str) -> BatchedVariantAgreement | None: ...

    def save(self, item: BatchedVariantAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedVariantAgreement]: ...


@dataclass
class MemoryBatchedVariantAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedVariantAgreement]
    order: list[str]

    def find(self, code: str) -> BatchedVariantAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedVariantAgreement) -> None:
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

    def list(self) -> list[BatchedVariantAgreement]:
        out: list[BatchedVariantAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_variant_agreement_store() -> BatchedVariantAgreementStore:
    return MemoryBatchedVariantAgreementStore(items={}, order=[])


@dataclass
class CachedBatchedVariantAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedVariantAgreementStore
    entries: dict[str, BatchedVariantAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedVariantAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedVariantAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedVariantAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedVariantAgreement]:
        return self.inner.list()


def new_cached_batched_variant_agreement_store(
    inner: MemoryBatchedVariantAgreementStore,
    ttl: int,
    clock: Clock,
) -> BatchedVariantAgreementStore:
    return CachedBatchedVariantAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedVariantAgreementQuery:
    """Selects batched variant agreements. Empty fields match all."""

    channel: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedVariantAgreement) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedVariantAgreement]) -> list[BatchedVariantAgreement]:
        matched: list[BatchedVariantAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_variant_agreements(
    store: BatchedVariantAgreementStore,
    query: BatchedVariantAgreementQuery,
) -> list[BatchedVariantAgreement]:
    return query.apply(store.list())


class BatchedVariantAgreementModifier(Protocol):
    """One step of the batched variant agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedVariantAgreement, value: float) -> float: ...


@dataclass
class PercentBatchedVariantAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedVariantAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedVariantAgreementFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: BatchedVariantAgreement, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class TieredBatchedVariantAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedVariantAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedVariantAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedVariantAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedVariantAgreementEngine:
    """Runs the batched variant agreement steps in order and keeps a trace of each."""

    steps: list[BatchedVariantAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedVariantAgreement) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[BatchedVariantAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_variant_agreement_engine() -> BatchedVariantAgreementEngine:
    return BatchedVariantAgreementEngine(
        steps=[PercentBatchedVariantAgreementAdjuster(percent=8.5), BatchedVariantAgreementFloorValueOffsetAdjuster(weight=1.85), TieredBatchedVariantAgreementAdjuster(bounds=[1701.0, 2023.0, 2076.0, 7783.0], rates=[0.89, 1.01, 0.9, 0.84]), RoundingBatchedVariantAgreementAdjuster(step=0.1)],
        trace=[],
        floor=0.5,
        ceiling=70143.1,
    )


@dataclass
class BatchedVariantAgreementReport:
    """Totals of batched variant agreements by channel."""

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


def build_batched_variant_agreement_report(
    title: str,
    items: list[BatchedVariantAgreement],
    clock: Clock,
) -> BatchedVariantAgreementReport:
    groups: dict[str, list[BatchedVariantAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedVariantAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return BatchedVariantAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedVariantAgreementManager:
    """Moves batched variant agreements through their life cycle and keeps a journal of what it did."""

    store: BatchedVariantAgreementStore
    validator: BatchedVariantAgreementValidator
    clock: Clock
    journal: list[str]
    engine: BatchedVariantAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched variant agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedVariantAgreementStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched variant agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedVariantAgreementStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched variant agreement {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_variant_agreement_manager(
    store: BatchedVariantAgreementStore,
    clock: Clock,
) -> BatchedVariantAgreementManager:
    return BatchedVariantAgreementManager(
        store=store,
        validator=default_batched_variant_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_variant_agreement_engine(),
    )


def batched_variant_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_batched_variant_agreement(score: float) -> str:
    """Names the band a batched variant agreement score falls in."""
    if score < 26.3:
        return "critical"
    if score < 54.9:
        return "low"
    if score < 65.7:
        return "elevated"
    return "ok"


def batched_variant_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96359.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96359.0:
            break
        spent += amount
        accepted += 1
    return accepted
