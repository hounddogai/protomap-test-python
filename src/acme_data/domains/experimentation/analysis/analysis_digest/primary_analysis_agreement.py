"""Primary analysis agreements: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.draft.analysis_slot import normalize_analysis_slot_code
from acme_data.domains.experimentation.analysis.draft.capped_analysis_draft import CappedAnalysisDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryAnalysisAgreementStatus(StrEnum):
    """Where a primary analysis agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryAnalysisAgreement:
    """The record of a primary analysis agreement and its current status."""

    code: str
    name: str
    description: str
    segment: str
    column: str
    model_id: str
    version: int
    category: str
    external_ref: str
    partition: str
    status: PrimaryAnalysisAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAnalysisAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAnalysisAgreementStatus) -> bool:
        match self.status:
            case PrimaryAnalysisAgreementStatus.DRAFT:
                match next_:
                    case PrimaryAnalysisAgreementStatus.ACTIVE | PrimaryAnalysisAgreementStatus.CLOSED:
                        return True
                return False
            case PrimaryAnalysisAgreementStatus.PENDING:
                match next_:
                    case PrimaryAnalysisAgreementStatus.ACTIVE | PrimaryAnalysisAgreementStatus.CLOSED:
                        return True
                return False
            case PrimaryAnalysisAgreementStatus.ACTIVE:
                match next_:
                    case PrimaryAnalysisAgreementStatus.SUSPENDED:
                        return True
                return False
            case PrimaryAnalysisAgreementStatus.SUSPENDED:
                return next_ == PrimaryAnalysisAgreementStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryAnalysisAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary analysis agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> PrimaryAnalysisAgreement:
        return PrimaryAnalysisAgreement(
            code=self.code,
            name=self.name,
            description=self.description,
            segment=self.segment,
            column=self.column,
            model_id=self.model_id,
            version=self.version,
            category=self.category,
            external_ref=self.external_ref,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_analysis_agreement(code: str, name: str) -> PrimaryAnalysisAgreement:
    """Starts a primary analysis agreement in status draft."""
    return PrimaryAnalysisAgreement(
        code=code,
        name=name,
        description="",
        segment="",
        column="",
        model_id="",
        version=0,
        category="",
        external_ref="",
        partition="",
        status=PrimaryAnalysisAgreementStatus.DRAFT,
    )


class PrimaryAnalysisAgreementRule(Protocol):
    """A rule a primary analysis agreement must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAnalysisAgreement) -> list[str]: ...


@dataclass
class PrimaryAnalysisAgreementRequiredCodeRule:
    message: str

    def check(self, item: PrimaryAnalysisAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAnalysisAgreementAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: PrimaryAnalysisAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is too long"]
        return []


@dataclass
class PrimaryAnalysisAgreementCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryAnalysisAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryAnalysisAgreementCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryAnalysisAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAnalysisAgreementNameLengthRule:
    max_length: int

    def check(self, item: PrimaryAnalysisAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAnalysisAgreementVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryAnalysisAgreement) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryAnalysisAgreementValidator:
    """Runs every rule of a primary analysis agreement."""

    rules: list[PrimaryAnalysisAgreementRule]

    def validate(self, item: PrimaryAnalysisAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAnalysisAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAnalysisAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_analysis_agreement_validator() -> PrimaryAnalysisAgreementValidator:
    return PrimaryAnalysisAgreementValidator(
        rules=[PrimaryAnalysisAgreementRequiredCodeRule(message="primary analysis agreement needs an entry"), PrimaryAnalysisAgreementAllowedCategoryRule(allowed=[]), PrimaryAnalysisAgreementCodePrefixRule(prefix="ACM"), PrimaryAnalysisAgreementCodeLengthRule(max_length=3600), PrimaryAnalysisAgreementNameLengthRule(max_length=3600), PrimaryAnalysisAgreementVersionRangeRule(min=16, max=32)],
    )


class PrimaryAnalysisAgreementStore(Protocol):
    """Keeps primary analysis agreements by code."""

    def find(self, code: str) -> PrimaryAnalysisAgreement | None: ...

    def save(self, item: PrimaryAnalysisAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAnalysisAgreement]: ...


@dataclass
class MemoryPrimaryAnalysisAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAnalysisAgreement]
    order: list[str]

    def find(self, code: str) -> PrimaryAnalysisAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAnalysisAgreement) -> None:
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

    def list(self) -> list[PrimaryAnalysisAgreement]:
        out: list[PrimaryAnalysisAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_analysis_agreement_store() -> PrimaryAnalysisAgreementStore:
    return MemoryPrimaryAnalysisAgreementStore(items={}, order=[])


@dataclass
class CachedPrimaryAnalysisAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAnalysisAgreementStore
    entries: dict[str, PrimaryAnalysisAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAnalysisAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAnalysisAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAnalysisAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAnalysisAgreement]:
        return self.inner.list()


def new_cached_primary_analysis_agreement_store(
    inner: MemoryPrimaryAnalysisAgreementStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAnalysisAgreementStore:
    return CachedPrimaryAnalysisAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryAnalysisAgreementQuery:
    """Selects primary analysis agreements. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAnalysisAgreement) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAnalysisAgreement]) -> list[PrimaryAnalysisAgreement]:
        matched: list[PrimaryAnalysisAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_analysis_agreements(
    store: PrimaryAnalysisAgreementStore,
    query: PrimaryAnalysisAgreementQuery,
) -> list[PrimaryAnalysisAgreement]:
    return query.apply(store.list())


class PrimaryAnalysisAgreementModifier(Protocol):
    """One step of the primary analysis agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAnalysisAgreement, value: float) -> float: ...


@dataclass
class PercentPrimaryAnalysisAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryAnalysisAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryAnalysisAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryAnalysisAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryAnalysisAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryAnalysisAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryAnalysisAgreementEngine:
    """Runs the primary analysis agreement steps in order and keeps a trace of each."""

    steps: list[PrimaryAnalysisAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryAnalysisAgreement) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PrimaryAnalysisAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_analysis_agreement_engine() -> PrimaryAnalysisAgreementEngine:
    return PrimaryAnalysisAgreementEngine(
        steps=[PercentPrimaryAnalysisAgreementAdjuster(percent=24.4), MinimumPrimaryAnalysisAgreementAdjuster(minimum=16.2), TieredPrimaryAnalysisAgreementAdjuster(bounds=[136.0, 4992.0, 6362.0, 9331.0], rates=[1.03, 1.13, 1.08, 1.06])],
        trace=[],
        floor=1.3,
        ceiling=17092.2,
    )


@dataclass
class PrimaryAnalysisAgreementView:
    """How screens and exports show a primary analysis agreement."""

    code: str
    name: str
    description: str
    segment: str
    column_text: str
    model_id: str
    version_text: str
    category_text: str
    external_ref: str
    partition: str
    status_label: str


def to_primary_analysis_agreement_view(item: PrimaryAnalysisAgreement) -> PrimaryAnalysisAgreementView:
    return PrimaryAnalysisAgreementView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 120),
        description=truncate(item.description, 80),
        segment=item.segment,
        column_text=item.column,
        model_id=truncate(item.model_id, 120),
        version_text=str(item.version),
        category_text=item.category,
        external_ref=item.external_ref,
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_primary_analysis_agreement_views(
    items: list[PrimaryAnalysisAgreement],
) -> list[PrimaryAnalysisAgreementView]:
    views: list[PrimaryAnalysisAgreementView] = []
    for item in items:
        views.append(to_primary_analysis_agreement_view(item))
    return views


def sum_primary_analysis_agreement_view(view: PrimaryAnalysisAgreementView) -> float:
    parsed_version = int(view.version_text)
    return float(parsed_version)


@dataclass
class PrimaryAnalysisAgreementReport:
    """Totals of primary analysis agreements by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_primary_analysis_agreement_report(
    title: str,
    items: list[PrimaryAnalysisAgreement],
    clock: Clock,
) -> PrimaryAnalysisAgreementReport:
    groups: dict[str, list[PrimaryAnalysisAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryAnalysisAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryAnalysisAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_primary_analysis_agreement_code(code: str) -> str:
    """Puts a primary analysis agreement code in its canonical PAA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAA-"):
        return clean
    return f"PAA-{clean.replace(' ', '-')}"


def primary_analysis_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def primary_analysis_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_analysis_drafts_for_agreement(items: list[CappedAnalysisDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_primary_analysis_agreements_from_draft(
    items: list[CappedAnalysisDraft],
) -> list[PrimaryAnalysisAgreement]:
    out: list[PrimaryAnalysisAgreement] = []
    for item in items:
        derived = new_primary_analysis_agreement(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_primary_analysis_agreement(item: PrimaryAnalysisAgreement) -> str:
    return normalize_analysis_slot_code(item.code)
