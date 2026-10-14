"""Certification mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CertificationMappingStatus(StrEnum):
    """Where a certification mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationMapping:
    """One certification mapping, with what the planners need to act on it."""

    code: str
    title: str
    bytes_scanned: int
    archived: bool
    country: str
    budget: float
    attributes: dict[str, str]
    null_ratio: float
    unit: str
    name: str
    freshness_hours: int
    status: CertificationMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationMappingStatus) -> bool:
        match self.status:
            case CertificationMappingStatus.OPEN:
                match next_:
                    case CertificationMappingStatus.RESOLVED:
                        return True
                return False
            case CertificationMappingStatus.IN_REVIEW:
                return next_ == CertificationMappingStatus.RESOLVED or next_ == CertificationMappingStatus.ARCHIVED
            case CertificationMappingStatus.RESOLVED:
                return next_ == CertificationMappingStatus.REOPENED or next_ == CertificationMappingStatus.ARCHIVED
            case CertificationMappingStatus.REOPENED:
                match next_:
                    case CertificationMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'certification mapping'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(float(self.bytes_scanned) - float(self.freshness_hours), 2)

    def copy(self) -> CertificationMapping:
        return CertificationMapping(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            archived=self.archived,
            country=self.country,
            budget=self.budget,
            attributes=self.attributes,
            null_ratio=self.null_ratio,
            unit=self.unit,
            name=self.name,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_certification_mapping(code: str, title: str) -> CertificationMapping:
    """Starts a certification mapping in status open."""
    return CertificationMapping(
        code=code,
        title=title,
        bytes_scanned=0,
        archived=False,
        country="",
        budget=0.0,
        attributes={},
        null_ratio=0.0,
        unit="",
        name="",
        freshness_hours=0,
        status=CertificationMappingStatus.OPEN,
    )


class CertificationMappingRule(Protocol):
    """A rule a certification mapping must pass. Check returns its problems, or none."""

    def check(self, item: CertificationMapping) -> list[str]: ...


@dataclass
class CertificationMappingTitleLengthRule:
    max_length: int

    def check(self, item: CertificationMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationMappingBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CertificationMapping) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationMappingBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CertificationMapping) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CertificationMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class CertificationMappingRequiredCodeRule:
    message: str

    def check(self, item: CertificationMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationMappingValidator:
    """Runs every rule of a certification mapping."""

    rules: list[CertificationMappingRule]

    def validate(self, item: CertificationMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_mapping_validator() -> CertificationMappingValidator:
    return CertificationMappingValidator(
        rules=[CertificationMappingTitleLengthRule(max_length=64), CertificationMappingBudgetRangeRule(min=5.3, max=3240.0), CertificationMappingBytesScannedRangeRule(min=16, max=255), CertificationMappingAllowedCodeRule(allowed=["regional", "capped"]), CertificationMappingRequiredCodeRule(message="certification mapping needs an entry")],
    )


class CertificationMappingStore(Protocol):
    """Keeps certification mappings by code."""

    def find(self, code: str) -> CertificationMapping | None: ...

    def save(self, item: CertificationMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationMapping]: ...


@dataclass
class MemoryCertificationMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationMapping]
    order: list[str]

    def find(self, code: str) -> CertificationMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationMapping) -> None:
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

    def list(self) -> list[CertificationMapping]:
        out: list[CertificationMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_mapping_store() -> CertificationMappingStore:
    return MemoryCertificationMappingStore(items={}, order=[])


@dataclass
class CachedCertificationMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationMappingStore
    entries: dict[str, CertificationMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationMapping]:
        return self.inner.list()


def new_cached_certification_mapping_store(
    inner: MemoryCertificationMappingStore,
    ttl: int,
    clock: Clock,
) -> CertificationMappingStore:
    return CachedCertificationMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationMappingQuery:
    """Selects certification mappings. Empty fields match all."""

    country: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationMapping) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationMapping]) -> list[CertificationMapping]:
        matched: list[CertificationMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_mappings(
    store: CertificationMappingStore,
    query: CertificationMappingQuery,
) -> list[CertificationMapping]:
    return query.apply(store.list())


class CertificationMappingStep(Protocol):
    """One step of the certification mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationMapping, value: float) -> float: ...


@dataclass
class TieredCertificationMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCertificationMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCertificationMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CertificationMappingBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: CertificationMapping, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class RoundingCertificationMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCertificationMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CertificationMappingEngine:
    """Runs the certification mapping steps in order and keeps a trace of each."""

    steps: list[CertificationMappingStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CertificationMapping) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[CertificationMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_certification_mapping_engine(flags: Registry) -> CertificationMappingEngine:
    return CertificationMappingEngine(
        steps=[TieredCertificationMappingAdjuster(bounds=[3194.0, 3314.0], rates=[0.81, 0.91]), MinimumCertificationMappingAdjuster(minimum=30.0), FlaggedCertificationMappingAdjuster(flags=flags, flag="certification-mapping-seasonal", percent=-4.6), CertificationMappingBudgetOffsetAdjuster(weight=0.55), RoundingCertificationMappingAdjuster(step=0.5), CapCertificationMappingAdjuster(cap=48368.0)],
        trace=[],
        floor=0.7,
        ceiling=45038.4,
    )


@dataclass
class CertificationMappingView:
    """How screens and exports show a certification mapping."""

    code_text: str
    title: str
    bytes_scanned: str
    archived: str
    country_text: str
    budget_text: str
    null_ratio: str
    unit_text: str
    name_text: str
    freshness_hours_text: str
    status_label: str


def to_certification_mapping_view(item: CertificationMapping) -> CertificationMappingView:
    return CertificationMappingView(
        code_text=item.code,
        title=item.title,
        bytes_scanned=str(item.bytes_scanned),
        archived=f"{item.archived}",
        country_text=truncate(item.country, 80),
        budget_text=format(item.budget, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        unit_text=item.unit,
        name_text=item.name,
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_certification_mapping_views(items: list[CertificationMapping]) -> list[CertificationMappingView]:
    views: list[CertificationMappingView] = []
    for item in items:
        views.append(to_certification_mapping_view(item))
    return views


def sum_certification_mapping_view(view: CertificationMappingView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_budget = float(view.budget_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_bytes_scanned) + parsed_budget + parsed_null_ratio


@dataclass
class CertificationMappingReport:
    """Totals of certification mappings by country."""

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


def build_certification_mapping_report(
    title: str,
    items: list[CertificationMapping],
    clock: Clock,
) -> CertificationMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return CertificationMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationMappingWorkflow:
    """Moves certification mappings through their life cycle and keeps a journal of what it did."""

    store: CertificationMappingStore
    validator: CertificationMappingValidator
    clock: Clock
    journal: list[str]
    engine: CertificationMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationMappingStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationMappingStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification mapping {code} not found")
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


def new_certification_mapping_workflow(
    store: CertificationMappingStore,
    clock: Clock,
    flags: Registry,
) -> CertificationMappingWorkflow:
    return CertificationMappingWorkflow(
        store=store,
        validator=default_certification_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_mapping_engine(flags),
    )


def classify_certification_mapping(score: float) -> str:
    """Names the band a certification mapping score falls in."""
    if score < 34.1:
        return "watch"
    if score < 64.0:
        return "elevated"
    if score < 90.4:
        return "medium"
    return "ok"


def certification_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
