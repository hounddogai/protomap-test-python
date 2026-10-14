"""Primary certification mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryCertificationMappingStatus(StrEnum):
    """Where a primary certification mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryCertificationMapping:
    """A primary certification mapping as the certification team keeps it."""

    code: str
    name: str
    reviewer: str
    ends_at: int
    attributes: dict[str, str]
    category: str
    model_id: str
    priority: int
    status: PrimaryCertificationMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCertificationMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCertificationMappingStatus) -> bool:
        match self.status:
            case PrimaryCertificationMappingStatus.OPEN:
                match next_:
                    case PrimaryCertificationMappingStatus.RESOLVED | PrimaryCertificationMappingStatus.ARCHIVED:
                        return True
                return False
            case PrimaryCertificationMappingStatus.IN_REVIEW:
                return next_ == PrimaryCertificationMappingStatus.RESOLVED
            case PrimaryCertificationMappingStatus.RESOLVED:
                match next_:
                    case PrimaryCertificationMappingStatus.REOPENED:
                        return True
                return False
            case PrimaryCertificationMappingStatus.REOPENED:
                return next_ == PrimaryCertificationMappingStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryCertificationMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary certification mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.ends_at) + float(self.priority), 2)

    def copy(self) -> PrimaryCertificationMapping:
        return PrimaryCertificationMapping(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            ends_at=self.ends_at,
            attributes=self.attributes,
            category=self.category,
            model_id=self.model_id,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_certification_mapping(code: str, name: str) -> PrimaryCertificationMapping:
    """Starts a primary certification mapping in status open."""
    return PrimaryCertificationMapping(
        code=code,
        name=name,
        reviewer="",
        ends_at=0,
        attributes={},
        category="",
        model_id="",
        priority=0,
        status=PrimaryCertificationMappingStatus.OPEN,
    )


class PrimaryCertificationMappingRule(Protocol):
    """A rule a primary certification mapping must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCertificationMapping) -> list[str]: ...


@dataclass
class PrimaryCertificationMappingRequiredNameRule:
    message: str

    def check(self, item: PrimaryCertificationMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationMappingReviewerLengthRule:
    max_length: int

    def check(self, item: PrimaryCertificationMapping) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCertificationMappingEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCertificationMapping) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCertificationMappingRequiredReviewerRule:
    message: str

    def check(self, item: PrimaryCertificationMapping) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationMappingRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCertificationMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationMappingValidator:
    """Runs every rule of a primary certification mapping."""

    rules: list[PrimaryCertificationMappingRule]

    def validate(self, item: PrimaryCertificationMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCertificationMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCertificationMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_certification_mapping_validator() -> PrimaryCertificationMappingValidator:
    return PrimaryCertificationMappingValidator(
        rules=[PrimaryCertificationMappingRequiredNameRule(message="primary certification mapping needs this field"), PrimaryCertificationMappingReviewerLengthRule(max_length=64), PrimaryCertificationMappingEndsAtRangeRule(min=1000, max=1000), PrimaryCertificationMappingRequiredReviewerRule(message="primary certification mapping needs an entry"), PrimaryCertificationMappingRequiredCodeRule(message="primary certification mapping needs this field")],
    )


class PrimaryCertificationMappingStore(Protocol):
    """Keeps primary certification mappings by code."""

    def find(self, code: str) -> PrimaryCertificationMapping | None: ...

    def save(self, item: PrimaryCertificationMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCertificationMapping]: ...


@dataclass
class MemoryPrimaryCertificationMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCertificationMapping]
    order: list[str]

    def find(self, code: str) -> PrimaryCertificationMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCertificationMapping) -> None:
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

    def list(self) -> list[PrimaryCertificationMapping]:
        out: list[PrimaryCertificationMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_certification_mapping_store() -> PrimaryCertificationMappingStore:
    return MemoryPrimaryCertificationMappingStore(items={}, order=[])


@dataclass
class CachedPrimaryCertificationMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCertificationMappingStore
    entries: dict[str, PrimaryCertificationMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCertificationMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCertificationMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCertificationMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCertificationMapping]:
        return self.inner.list()


def new_cached_primary_certification_mapping_store(
    inner: MemoryPrimaryCertificationMappingStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCertificationMappingStore:
    return CachedPrimaryCertificationMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCertificationMappingQuery:
    """Selects primary certification mappings. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCertificationMapping) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCertificationMapping]) -> list[PrimaryCertificationMapping]:
        matched: list[PrimaryCertificationMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_certification_mappings(
    store: PrimaryCertificationMappingStore,
    query: PrimaryCertificationMappingQuery,
) -> list[PrimaryCertificationMapping]:
    return query.apply(store.list())


class PrimaryCertificationMappingStep(Protocol):
    """One step of the primary certification mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCertificationMapping, value: float) -> float: ...


@dataclass
class CapPrimaryCertificationMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCertificationMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryCertificationMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryCertificationMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryPrimaryCertificationMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PrimaryCertificationMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryCertificationMappingPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: PrimaryCertificationMapping, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PrimaryCertificationMappingEngine:
    """Runs the primary certification mapping steps in order and keeps a trace of each."""

    steps: list[PrimaryCertificationMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryCertificationMapping) -> float:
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

    def evaluate_all(self, items: list[PrimaryCertificationMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_certification_mapping_engine(flags: Registry) -> PrimaryCertificationMappingEngine:
    return PrimaryCertificationMappingEngine(
        steps=[CapPrimaryCertificationMappingAdjuster(cap=27022.0), FlaggedPrimaryCertificationMappingAdjuster(flags=flags, flag="primary-certification-mapping-fallback", percent=-5.2), CategoryPrimaryCertificationMappingAdjuster(factors={"north": 0.7, "central": 1.35, "retail": 0.83}), PrimaryCertificationMappingPriorityOffsetAdjuster(weight=1.25)],
        trace=[],
        floor=4.7,
        ceiling=55789.4,
    )


@dataclass
class PrimaryCertificationMappingView:
    """How screens and exports show a primary certification mapping."""

    code: str
    name_text: str
    reviewer_text: str
    ends_at_text: str
    category_text: str
    model_id_text: str
    priority: str
    status_label: str


def to_primary_certification_mapping_view(item: PrimaryCertificationMapping) -> PrimaryCertificationMappingView:
    return PrimaryCertificationMappingView(
        code=truncate(item.code, 40),
        name_text=item.name,
        reviewer_text=item.reviewer,
        ends_at_text=str(item.ends_at),
        category_text=truncate(item.category, 40),
        model_id_text=truncate(item.model_id, 80),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_primary_certification_mapping_views(
    items: list[PrimaryCertificationMapping],
) -> list[PrimaryCertificationMappingView]:
    views: list[PrimaryCertificationMappingView] = []
    for item in items:
        views.append(to_primary_certification_mapping_view(item))
    return views


def sum_primary_certification_mapping_view(view: PrimaryCertificationMappingView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_priority = int(view.priority)
    return float(parsed_ends_at) + float(parsed_priority)


@dataclass
class PrimaryCertificationMappingReport:
    """Totals of primary certification mappings by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_primary_certification_mapping_report(
    title: str,
    items: list[PrimaryCertificationMapping],
    clock: Clock,
) -> PrimaryCertificationMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryCertificationMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryCertificationMappingService:
    """Moves primary certification mappings through their life cycle and keeps a journal of what it did."""

    store: PrimaryCertificationMappingStore
    validator: PrimaryCertificationMappingValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryCertificationMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary certification mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryCertificationMappingStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary certification mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryCertificationMappingStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary certification mapping {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_primary_certification_mapping_service(
    store: PrimaryCertificationMappingStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryCertificationMappingService:
    return PrimaryCertificationMappingService(
        store=store,
        validator=default_primary_certification_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_certification_mapping_engine(flags),
    )


def classify_primary_certification_mapping(score: float) -> str:
    """Names the band a primary certification mapping score falls in."""
    if score < 10.0:
        return "medium"
    if score < 61.0:
        return "minimal"
    if score < 91.1:
        return "elevated"
    if score < 92.4:
        return "high"
    return "low"


def probe_primary_certification_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-certification-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
