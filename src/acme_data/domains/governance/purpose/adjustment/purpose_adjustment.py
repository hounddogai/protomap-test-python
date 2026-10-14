"""Purpose adjustments: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.segment.legacy_purpose_checkpoint import (
    LegacyPurposeCheckpoint,
    normalize_legacy_purpose_checkpoint_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeAdjustmentStatus(StrEnum):
    """Where a purpose adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PurposeAdjustment:
    """A purpose adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    contact_email: str
    notes: str
    owner_id: str
    schema_version: int
    status: PurposeAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PurposeAdjustmentStatus) -> bool:
        match self.status:
            case PurposeAdjustmentStatus.REQUESTED:
                return next_ == PurposeAdjustmentStatus.GRANTED or next_ == PurposeAdjustmentStatus.REVOKED
            case PurposeAdjustmentStatus.GRANTED:
                match next_:
                    case PurposeAdjustmentStatus.REVOKED:
                        return True
                return False
            case PurposeAdjustmentStatus.REVOKED:
                return next_ == PurposeAdjustmentStatus.EXPIRED
        return False

    def move_to(self, next_: PurposeAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> PurposeAdjustment:
        return PurposeAdjustment(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            notes=self.notes,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_purpose_adjustment(code: str, name: str) -> PurposeAdjustment:
    """Starts a purpose adjustment in status requested."""
    return PurposeAdjustment(
        code=code,
        name=name,
        contact_email="",
        notes="",
        owner_id="",
        schema_version=0,
        status=PurposeAdjustmentStatus.REQUESTED,
    )


class PurposeAdjustmentRule(Protocol):
    """A rule a purpose adjustment must pass. Check returns its problems, or none."""

    def check(self, item: PurposeAdjustment) -> list[str]: ...


@dataclass
class PurposeAdjustmentContactEmailLengthRule:
    max_length: int

    def check(self, item: PurposeAdjustment) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: PurposeAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: PurposeAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAdjustmentRequiredContactEmailRule:
    message: str

    def check(self, item: PurposeAdjustment) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeAdjustmentSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PurposeAdjustment) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class PurposeAdjustmentNotesLengthRule:
    max_length: int

    def check(self, item: PurposeAdjustment) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeAdjustmentValidator:
    """Runs every rule of a purpose adjustment."""

    rules: list[PurposeAdjustmentRule]

    def validate(self, item: PurposeAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_adjustment_validator() -> PurposeAdjustmentValidator:
    return PurposeAdjustmentValidator(
        rules=[PurposeAdjustmentContactEmailLengthRule(max_length=64), PurposeAdjustmentRequiredCodeRule(message="purpose adjustment needs this field"), PurposeAdjustmentCodeLengthRule(max_length=255), PurposeAdjustmentRequiredContactEmailRule(message="purpose adjustment needs this field"), PurposeAdjustmentSchemaVersionRangeRule(min=255, max=1000), PurposeAdjustmentNotesLengthRule(max_length=32)],
    )


class PurposeAdjustmentStore(Protocol):
    """Keeps purpose adjustments by code."""

    def find(self, code: str) -> PurposeAdjustment | None: ...

    def save(self, item: PurposeAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeAdjustment]: ...


@dataclass
class MemoryPurposeAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeAdjustment]
    order: list[str]

    def find(self, code: str) -> PurposeAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeAdjustment) -> None:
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

    def list(self) -> list[PurposeAdjustment]:
        out: list[PurposeAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_adjustment_store() -> PurposeAdjustmentStore:
    return MemoryPurposeAdjustmentStore(items={}, order=[])


@dataclass
class CachedPurposeAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeAdjustmentStore
    entries: dict[str, PurposeAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeAdjustment]:
        return self.inner.list()


def new_cached_purpose_adjustment_store(
    inner: MemoryPurposeAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> PurposeAdjustmentStore:
    return CachedPurposeAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeAdjustmentQuery:
    """Selects purpose adjustments. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeAdjustment]) -> list[PurposeAdjustment]:
        matched: list[PurposeAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_adjustments(
    store: PurposeAdjustmentStore,
    query: PurposeAdjustmentQuery,
) -> list[PurposeAdjustment]:
    return query.apply(store.list())


class PurposeAdjustmentFactor(Protocol):
    """One step of the purpose adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeAdjustment, value: float) -> float: ...


@dataclass
class PercentPurposeAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPurposeAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPurposeAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPurposeAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PurposeAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PurposeAdjustmentEngine:
    """Runs the purpose adjustment steps in order and keeps a trace of each."""

    steps: list[PurposeAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PurposeAdjustment) -> float:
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

    def evaluate_all(self, items: list[PurposeAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_purpose_adjustment_engine(flags: Registry) -> PurposeAdjustmentEngine:
    return PurposeAdjustmentEngine(
        steps=[PercentPurposeAdjustmentAdjuster(percent=-18.4), FlaggedPurposeAdjustmentAdjuster(flags=flags, flag="purpose-adjustment-tiered", percent=-8.1), TieredPurposeAdjustmentAdjuster(bounds=[5164.0, 8057.0], rates=[1.15, 0.91]), RoundingPurposeAdjustmentAdjuster(step=0.05)],
        trace=[],
        floor=4.9,
        ceiling=86489.6,
    )


@dataclass
class PurposeAdjustmentView:
    """How screens and exports show a purpose adjustment."""

    code_text: str
    name: str
    contact_email: str
    notes: str
    owner_id_text: str
    schema_version: str
    status_label: str


def to_purpose_adjustment_view(item: PurposeAdjustment) -> PurposeAdjustmentView:
    return PurposeAdjustmentView(
        code_text=truncate(item.code, 64),
        name=item.name,
        contact_email=item.contact_email,
        notes=item.notes,
        owner_id_text=item.owner_id,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_adjustment_views(items: list[PurposeAdjustment]) -> list[PurposeAdjustmentView]:
    views: list[PurposeAdjustmentView] = []
    for item in items:
        views.append(to_purpose_adjustment_view(item))
    return views


def sum_purpose_adjustment_view(view: PurposeAdjustmentView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class PurposeAdjustmentReport:
    """Totals of purpose adjustments by name."""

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


def build_purpose_adjustment_report(
    title: str,
    items: list[PurposeAdjustment],
    clock: Clock,
) -> PurposeAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PurposeAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_purpose_adjustment_code(code: str) -> str:
    """Puts a purpose adjustment code in its canonical PA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PA-"):
        return clean
    return f"PA-{clean.replace(' ', '-')}"


def purpose_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40432.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40432.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_purpose_checkpoints_for_adjustment(items: list[LegacyPurposeCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_purpose_adjustments_from_checkpoint(items: list[LegacyPurposeCheckpoint]) -> list[PurposeAdjustment]:
    out: list[PurposeAdjustment] = []
    for item in items:
        derived = new_purpose_adjustment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_purpose_adjustment(item: PurposeAdjustment) -> str:
    return normalize_legacy_purpose_checkpoint_code(item.code)
