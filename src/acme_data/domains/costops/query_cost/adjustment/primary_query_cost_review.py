"""Primary query cost reviews: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryQueryCostReviewStatus(StrEnum):
    """Where a primary query cost review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryQueryCostReview:
    """A primary query cost review. Its code is unique within a tenant."""

    code: str
    title: str
    version: int
    floor_value: float
    discount: float
    capacity: int
    weight: float
    minimum: float
    checksum: str
    summary: str
    status: PrimaryQueryCostReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryCostReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryCostReviewStatus) -> bool:
        match self.status:
            case PrimaryQueryCostReviewStatus.IDLE:
                match next_:
                    case PrimaryQueryCostReviewStatus.READY | PrimaryQueryCostReviewStatus.DRAINING:
                        return True
                return False
            case PrimaryQueryCostReviewStatus.WARMING:
                return next_ == PrimaryQueryCostReviewStatus.READY
            case PrimaryQueryCostReviewStatus.READY:
                return next_ == PrimaryQueryCostReviewStatus.DRAINING or next_ == PrimaryQueryCostReviewStatus.STOPPED
            case PrimaryQueryCostReviewStatus.DRAINING:
                match next_:
                    case PrimaryQueryCostReviewStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryQueryCostReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query cost review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.capacity) - float(self.version), 2)

    def copy(self) -> PrimaryQueryCostReview:
        return PrimaryQueryCostReview(
            code=self.code,
            title=self.title,
            version=self.version,
            floor_value=self.floor_value,
            discount=self.discount,
            capacity=self.capacity,
            weight=self.weight,
            minimum=self.minimum,
            checksum=self.checksum,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_query_cost_review(code: str, title: str) -> PrimaryQueryCostReview:
    """Starts a primary query cost review in status idle."""
    return PrimaryQueryCostReview(
        code=code,
        title=title,
        version=0,
        floor_value=0.0,
        discount=0.0,
        capacity=0,
        weight=0.0,
        minimum=0.0,
        checksum="",
        summary="",
        status=PrimaryQueryCostReviewStatus.IDLE,
    )


class PrimaryQueryCostReviewRule(Protocol):
    """A rule a primary query cost review must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryCostReview) -> list[str]: ...


@dataclass
class PrimaryQueryCostReviewVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryQueryCostReview) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class PrimaryQueryCostReviewFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryQueryCostReview) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class PrimaryQueryCostReviewAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryQueryCostReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class PrimaryQueryCostReviewRequiredCodeRule:
    message: str

    def check(self, item: PrimaryQueryCostReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostReviewValidator:
    """Runs every rule of a primary query cost review."""

    rules: list[PrimaryQueryCostReviewRule]

    def validate(self, item: PrimaryQueryCostReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryCostReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryCostReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_cost_review_validator() -> PrimaryQueryCostReviewValidator:
    return PrimaryQueryCostReviewValidator(
        rules=[PrimaryQueryCostReviewVersionRangeRule(min=64, max=255), PrimaryQueryCostReviewFloorValueRangeRule(min=0.2, max=973.9), PrimaryQueryCostReviewAllowedCodeRule(allowed=["global"]), PrimaryQueryCostReviewRequiredCodeRule(message="primary query cost review needs a value")],
    )


class PrimaryQueryCostReviewStore(Protocol):
    """Keeps primary query cost reviews by code."""

    def find(self, code: str) -> PrimaryQueryCostReview | None: ...

    def save(self, item: PrimaryQueryCostReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQueryCostReview]: ...


@dataclass
class MemoryPrimaryQueryCostReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQueryCostReview]
    order: list[str]

    def find(self, code: str) -> PrimaryQueryCostReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQueryCostReview) -> None:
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

    def list(self) -> list[PrimaryQueryCostReview]:
        out: list[PrimaryQueryCostReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_query_cost_review_store() -> PrimaryQueryCostReviewStore:
    return MemoryPrimaryQueryCostReviewStore(items={}, order=[])


@dataclass
class CachedPrimaryQueryCostReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQueryCostReviewStore
    entries: dict[str, PrimaryQueryCostReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQueryCostReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQueryCostReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQueryCostReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQueryCostReview]:
        return self.inner.list()


def new_cached_primary_query_cost_review_store(
    inner: MemoryPrimaryQueryCostReviewStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQueryCostReviewStore:
    return CachedPrimaryQueryCostReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQueryCostReviewQuery:
    """Selects primary query cost reviews. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQueryCostReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQueryCostReview]) -> list[PrimaryQueryCostReview]:
        matched: list[PrimaryQueryCostReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_query_cost_reviews(
    store: PrimaryQueryCostReviewStore,
    query: PrimaryQueryCostReviewQuery,
) -> list[PrimaryQueryCostReview]:
    return query.apply(store.list())


class PrimaryQueryCostReviewFactor(Protocol):
    """One step of the primary query cost review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryQueryCostReview, value: float) -> float: ...


@dataclass
class MinimumPrimaryQueryCostReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryQueryCostReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryQueryCostReviewVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: PrimaryQueryCostReview, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class TitlePrimaryQueryCostReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryQueryCostReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPrimaryQueryCostReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryQueryCostReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPrimaryQueryCostReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryQueryCostReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryQueryCostReviewEngine:
    """Runs the primary query cost review steps in order and keeps a trace of each."""

    steps: list[PrimaryQueryCostReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryQueryCostReview) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[PrimaryQueryCostReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_query_cost_review_engine() -> PrimaryQueryCostReviewEngine:
    return PrimaryQueryCostReviewEngine(
        steps=[MinimumPrimaryQueryCostReviewAdjuster(minimum=30.4), PrimaryQueryCostReviewVersionOffsetAdjuster(weight=0.9), TitlePrimaryQueryCostReviewAdjuster(factors={"east": 0.96, "central": 0.79, "north": 1.02}), CapPrimaryQueryCostReviewAdjuster(cap=33775.0), TieredPrimaryQueryCostReviewAdjuster(bounds=[3843.0, 8059.0], rates=[1.06, 1.01])],
        trace=[],
        floor=4.5,
        ceiling=36103.6,
    )


@dataclass
class PrimaryQueryCostReviewReport:
    """Totals of primary query cost reviews by title."""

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


def build_primary_query_cost_review_report(
    title: str,
    items: list[PrimaryQueryCostReview],
    clock: Clock,
) -> PrimaryQueryCostReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryQueryCostReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryQueryCostReviewWorkflow:
    """Moves primary query cost reviews through their life cycle and keeps a journal of what it did."""

    store: PrimaryQueryCostReviewStore
    validator: PrimaryQueryCostReviewValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryQueryCostReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query cost review {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryQueryCostReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query cost review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryQueryCostReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary query cost review {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_primary_query_cost_review_workflow(
    store: PrimaryQueryCostReviewStore,
    clock: Clock,
) -> PrimaryQueryCostReviewWorkflow:
    return PrimaryQueryCostReviewWorkflow(
        store=store,
        validator=default_primary_query_cost_review_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_query_cost_review_engine(),
    )


def normalize_primary_query_cost_review_code(code: str) -> str:
    """Puts a primary query cost review code in its canonical PQCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PQCR-"):
        return clean
    return f"PQCR-{clean.replace(' ', '-')}"


def classify_primary_query_cost_review(score: float) -> str:
    """Names the band a primary query cost review score falls in."""
    if score < 22.2:
        return "low"
    if score < 33.3:
        return "high"
    if score < 44.2:
        return "ok"
    if score < 83.7:
        return "elevated"
    return "medium"


def merge_primary_query_cost_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
