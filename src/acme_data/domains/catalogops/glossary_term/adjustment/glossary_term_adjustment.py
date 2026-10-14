"""Glossary term adjustments: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class GlossaryTermAdjustmentStatus(StrEnum):
    """Where a glossary term adjustment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlossaryTermAdjustment:
    """One glossary term adjustment, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    schema_version: int
    version: int
    owner_team: str
    status: GlossaryTermAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermAdjustmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermAdjustmentStatus) -> bool:
        match self.status:
            case GlossaryTermAdjustmentStatus.NEW:
                match next_:
                    case GlossaryTermAdjustmentStatus.DONE | GlossaryTermAdjustmentStatus.FAILED:
                        return True
                return False
            case GlossaryTermAdjustmentStatus.QUEUED:
                match next_:
                    case GlossaryTermAdjustmentStatus.DONE:
                        return True
                return False
            case GlossaryTermAdjustmentStatus.RUNNING:
                match next_:
                    case GlossaryTermAdjustmentStatus.DONE:
                        return True
                return False
            case GlossaryTermAdjustmentStatus.DONE:
                match next_:
                    case GlossaryTermAdjustmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'glossary term adjustment'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.schema_version) - float(self.version), 2)

    def copy(self) -> GlossaryTermAdjustment:
        return GlossaryTermAdjustment(
            code=self.code,
            title=self.title,
            label=self.label,
            schema_version=self.schema_version,
            version=self.version,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_glossary_term_adjustment(code: str, title: str) -> GlossaryTermAdjustment:
    """Starts a glossary term adjustment in status new."""
    return GlossaryTermAdjustment(
        code=code,
        title=title,
        label="",
        schema_version=0,
        version=0,
        owner_team="",
        status=GlossaryTermAdjustmentStatus.NEW,
    )


class GlossaryTermAdjustmentRule(Protocol):
    """A rule a glossary term adjustment must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermAdjustment) -> list[str]: ...


@dataclass
class GlossaryTermAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermAdjustmentRequiredLabelRule:
    message: str

    def check(self, item: GlossaryTermAdjustment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermAdjustmentAllowedTitleRule:
    allowed: list[str]

    def check(self, item: GlossaryTermAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class GlossaryTermAdjustmentValidator:
    """Runs every rule of a glossary term adjustment."""

    rules: list[GlossaryTermAdjustmentRule]

    def validate(self, item: GlossaryTermAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlossaryTermAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_adjustment_validator() -> GlossaryTermAdjustmentValidator:
    return GlossaryTermAdjustmentValidator(
        rules=[GlossaryTermAdjustmentCodePrefixRule(prefix="REF"), GlossaryTermAdjustmentRequiredLabelRule(message="glossary term adjustment needs this field"), GlossaryTermAdjustmentAllowedTitleRule(allowed=["tiered", "default", "global"])],
    )


class GlossaryTermAdjustmentStore(Protocol):
    """Keeps glossary term adjustments by code."""

    def find(self, code: str) -> GlossaryTermAdjustment | None: ...

    def save(self, item: GlossaryTermAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermAdjustment]: ...


@dataclass
class MemoryGlossaryTermAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermAdjustment]
    order: list[str]

    def find(self, code: str) -> GlossaryTermAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermAdjustment) -> None:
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

    def list(self) -> list[GlossaryTermAdjustment]:
        out: list[GlossaryTermAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_adjustment_store() -> GlossaryTermAdjustmentStore:
    return MemoryGlossaryTermAdjustmentStore(items={}, order=[])


@dataclass
class CachedGlossaryTermAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermAdjustmentStore
    entries: dict[str, GlossaryTermAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermAdjustment]:
        return self.inner.list()


def new_cached_glossary_term_adjustment_store(
    inner: MemoryGlossaryTermAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermAdjustmentStore:
    return CachedGlossaryTermAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermAdjustmentQuery:
    """Selects glossary term adjustments. Empty fields match all."""

    owner_team: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermAdjustment) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermAdjustment]) -> list[GlossaryTermAdjustment]:
        matched: list[GlossaryTermAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_adjustments(
    store: GlossaryTermAdjustmentStore,
    query: GlossaryTermAdjustmentQuery,
) -> list[GlossaryTermAdjustment]:
    return query.apply(store.list())


class GlossaryTermAdjustmentFactor(Protocol):
    """One step of the glossary term adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermAdjustment, value: float) -> float: ...


@dataclass
class TieredGlossaryTermAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlossaryTermAdjustmentSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: GlossaryTermAdjustment, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class CapGlossaryTermAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlossaryTermAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlossaryTermAdjustmentEngine:
    """Runs the glossary term adjustment steps in order and keeps a trace of each."""

    steps: list[GlossaryTermAdjustmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlossaryTermAdjustment) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlossaryTermAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_glossary_term_adjustment_engine() -> GlossaryTermAdjustmentEngine:
    return GlossaryTermAdjustmentEngine(
        steps=[TieredGlossaryTermAdjustmentAdjuster(bounds=[439.0, 3715.0, 3754.0, 5873.0], rates=[0.96, 0.88, 1.06, 0.89]), GlossaryTermAdjustmentSchemaVersionOffsetAdjuster(weight=1.67), CapGlossaryTermAdjustmentAdjuster(cap=28813.0)],
        trace=[],
        floor=2.9,
        ceiling=33022.1,
    )


def glossary_term_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89894.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89894.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_glossary_term_adjustment_code(code: str) -> str:
    """Puts a glossary term adjustment code in its canonical GTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTA-"):
        return clean
    return f"GTA-{clean.replace(' ', '-')}"


def glossary_term_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
