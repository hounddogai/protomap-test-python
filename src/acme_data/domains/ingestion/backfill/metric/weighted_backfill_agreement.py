"""Weighted backfill agreements: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedBackfillAgreementStatus(StrEnum):
    """Where a weighted backfill agreement is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedBackfillAgreement:
    """One weighted backfill agreement, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    partition: str
    approved: bool
    status: WeightedBackfillAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedBackfillAgreementStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedBackfillAgreementStatus) -> bool:
        match self.status:
            case WeightedBackfillAgreementStatus.CREATED:
                match next_:
                    case WeightedBackfillAgreementStatus.PUBLISHED:
                        return True
                return False
            case WeightedBackfillAgreementStatus.VALIDATED:
                return next_ == WeightedBackfillAgreementStatus.RETIRED
            case WeightedBackfillAgreementStatus.PUBLISHED:
                return next_ == WeightedBackfillAgreementStatus.RETIRED
        return False

    def move_to(self, next_: WeightedBackfillAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted backfill agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.cost

    def copy(self) -> WeightedBackfillAgreement:
        return WeightedBackfillAgreement(
            code=self.code,
            title=self.title,
            cost=self.cost,
            partition=self.partition,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_backfill_agreement(code: str, title: str) -> WeightedBackfillAgreement:
    """Starts a weighted backfill agreement in status created."""
    return WeightedBackfillAgreement(
        code=code,
        title=title,
        cost=0.0,
        partition="",
        approved=False,
        status=WeightedBackfillAgreementStatus.CREATED,
    )


class WeightedBackfillAgreementRule(Protocol):
    """A rule a weighted backfill agreement must pass. Check returns its problems, or none."""

    def check(self, item: WeightedBackfillAgreement) -> list[str]: ...


@dataclass
class WeightedBackfillAgreementCostRangeRule:
    min: float
    max: float

    def check(self, item: WeightedBackfillAgreement) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class WeightedBackfillAgreementApprovedGuardRule:
    limit: float

    def check(self, item: WeightedBackfillAgreement) -> list[str]:
        if item.approved and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while approved"]
        return []


@dataclass
class WeightedBackfillAgreementRequiredPartitionRule:
    message: str

    def check(self, item: WeightedBackfillAgreement) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedBackfillAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedBackfillAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class WeightedBackfillAgreementTitleLengthRule:
    max_length: int

    def check(self, item: WeightedBackfillAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedBackfillAgreementRequiredTitleRule:
    message: str

    def check(self, item: WeightedBackfillAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedBackfillAgreementValidator:
    """Runs every rule of a weighted backfill agreement."""

    rules: list[WeightedBackfillAgreementRule]

    def validate(self, item: WeightedBackfillAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedBackfillAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedBackfillAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_backfill_agreement_validator() -> WeightedBackfillAgreementValidator:
    return WeightedBackfillAgreementValidator(
        rules=[WeightedBackfillAgreementCostRangeRule(min=3.7, max=1080.6), WeightedBackfillAgreementApprovedGuardRule(limit=6.3), WeightedBackfillAgreementRequiredPartitionRule(message="weighted backfill agreement needs an entry"), WeightedBackfillAgreementAllowedCodeRule(allowed=[]), WeightedBackfillAgreementTitleLengthRule(max_length=255), WeightedBackfillAgreementRequiredTitleRule(message="weighted backfill agreement needs a value")],
    )


class WeightedBackfillAgreementStore(Protocol):
    """Keeps weighted backfill agreements by code."""

    def find(self, code: str) -> WeightedBackfillAgreement | None: ...

    def save(self, item: WeightedBackfillAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedBackfillAgreement]: ...


@dataclass
class MemoryWeightedBackfillAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedBackfillAgreement]
    order: list[str]

    def find(self, code: str) -> WeightedBackfillAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedBackfillAgreement) -> None:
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

    def list(self) -> list[WeightedBackfillAgreement]:
        out: list[WeightedBackfillAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_backfill_agreement_store() -> WeightedBackfillAgreementStore:
    return MemoryWeightedBackfillAgreementStore(items={}, order=[])


@dataclass
class CachedWeightedBackfillAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedBackfillAgreementStore
    entries: dict[str, WeightedBackfillAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedBackfillAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedBackfillAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedBackfillAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedBackfillAgreement]:
        return self.inner.list()


def new_cached_weighted_backfill_agreement_store(
    inner: MemoryWeightedBackfillAgreementStore,
    ttl: int,
    clock: Clock,
) -> WeightedBackfillAgreementStore:
    return CachedWeightedBackfillAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedBackfillAgreementQuery:
    """Selects weighted backfill agreements. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedBackfillAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedBackfillAgreement]) -> list[WeightedBackfillAgreement]:
        matched: list[WeightedBackfillAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_backfill_agreements(
    store: WeightedBackfillAgreementStore,
    query: WeightedBackfillAgreementQuery,
) -> list[WeightedBackfillAgreement]:
    return query.apply(store.list())


class WeightedBackfillAgreementAdjuster(Protocol):
    """One step of the weighted backfill agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedBackfillAgreement, value: float) -> float: ...


@dataclass
class FlaggedWeightedBackfillAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedBackfillAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedBackfillAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedBackfillAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedBackfillAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedBackfillAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedBackfillAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedBackfillAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedBackfillAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedBackfillAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedBackfillAgreementEngine:
    """Runs the weighted backfill agreement steps in order and keeps a trace of each."""

    steps: list[WeightedBackfillAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedBackfillAgreement) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedBackfillAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_backfill_agreement_engine(flags: Registry) -> WeightedBackfillAgreementEngine:
    return WeightedBackfillAgreementEngine(
        steps=[FlaggedWeightedBackfillAgreementAdjuster(flags=flags, flag="weighted-backfill-agreement-pending", percent=1.9), RoundingWeightedBackfillAgreementAdjuster(step=0.1), PercentWeightedBackfillAgreementAdjuster(percent=19.0), MinimumWeightedBackfillAgreementAdjuster(minimum=24.7), TieredWeightedBackfillAgreementAdjuster(bounds=[4241.0, 4301.0], rates=[0.88, 0.93])],
        trace=[],
        floor=4.7,
        ceiling=87647.1,
    )


@dataclass
class WeightedBackfillAgreementView:
    """How screens and exports show a weighted backfill agreement."""

    code: str
    title: str
    cost: str
    partition: str
    approved: str
    status_label: str


def to_weighted_backfill_agreement_view(item: WeightedBackfillAgreement) -> WeightedBackfillAgreementView:
    return WeightedBackfillAgreementView(
        code=item.code,
        title=item.title,
        cost=format(item.cost, ".2f"),
        partition=item.partition,
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_weighted_backfill_agreement_views(
    items: list[WeightedBackfillAgreement],
) -> list[WeightedBackfillAgreementView]:
    views: list[WeightedBackfillAgreementView] = []
    for item in items:
        views.append(to_weighted_backfill_agreement_view(item))
    return views


def sum_weighted_backfill_agreement_view(view: WeightedBackfillAgreementView) -> float:
    parsed_cost = float(view.cost)
    return parsed_cost


@dataclass
class WeightedBackfillAgreementReport:
    """Totals of weighted backfill agreements by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_weighted_backfill_agreement_report(
    title: str,
    items: list[WeightedBackfillAgreement],
    clock: Clock,
) -> WeightedBackfillAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedBackfillAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedBackfillAgreementManager:
    """Moves weighted backfill agreements through their life cycle and keeps a journal of what it did."""

    store: WeightedBackfillAgreementStore
    validator: WeightedBackfillAgreementValidator
    clock: Clock
    journal: list[str]
    engine: WeightedBackfillAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted backfill agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedBackfillAgreementStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted backfill agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedBackfillAgreementStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted backfill agreement {code} not found")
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


def new_weighted_backfill_agreement_manager(
    store: WeightedBackfillAgreementStore,
    clock: Clock,
    flags: Registry,
) -> WeightedBackfillAgreementManager:
    return WeightedBackfillAgreementManager(
        store=store,
        validator=default_weighted_backfill_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_backfill_agreement_engine(flags),
    )


def normalize_weighted_backfill_agreement_code(code: str) -> str:
    """Puts a weighted backfill agreement code in its canonical WBA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WBA-"):
        return clean
    return f"WBA-{clean.replace(' ', '-')}"


def classify_weighted_backfill_agreement(score: float) -> str:
    """Names the band a weighted backfill agreement score falls in."""
    if score < 39.7:
        return "watch"
    if score < 81.5:
        return "high"
    return "medium"
