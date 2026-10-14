"""Legacy view overrides: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.segment.primary_measure_segment import (
    normalize_primary_measure_segment_code,
)
from acme_data.domains.semantic.measure.segment.tiered_measure_slot import TieredMeasureSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyViewOverrideStatus(StrEnum):
    """Where a legacy view override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyViewOverride:
    """The record of a legacy view override and its current status."""

    code: str
    name: str
    score: float
    pinned: bool
    revision: int
    created_at: int
    budget: float
    limit: int
    bytes_scanned: int
    sequence: int
    attempts: int
    status: LegacyViewOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyViewOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyViewOverrideStatus) -> bool:
        match self.status:
            case LegacyViewOverrideStatus.DRAFT:
                return next_ == LegacyViewOverrideStatus.ACTIVE
            case LegacyViewOverrideStatus.PENDING:
                match next_:
                    case LegacyViewOverrideStatus.ACTIVE:
                        return True
                return False
            case LegacyViewOverrideStatus.ACTIVE:
                match next_:
                    case LegacyViewOverrideStatus.SUSPENDED | LegacyViewOverrideStatus.CLOSED:
                        return True
                return False
            case LegacyViewOverrideStatus.SUSPENDED:
                match next_:
                    case LegacyViewOverrideStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyViewOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy view override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.sequence) - float(self.bytes_scanned), 2)

    def copy(self) -> LegacyViewOverride:
        return LegacyViewOverride(
            code=self.code,
            name=self.name,
            score=self.score,
            pinned=self.pinned,
            revision=self.revision,
            created_at=self.created_at,
            budget=self.budget,
            limit=self.limit,
            bytes_scanned=self.bytes_scanned,
            sequence=self.sequence,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_view_override(code: str, name: str) -> LegacyViewOverride:
    """Starts a legacy view override in status draft."""
    return LegacyViewOverride(
        code=code,
        name=name,
        score=0.0,
        pinned=False,
        revision=0,
        created_at=0,
        budget=0.0,
        limit=0,
        bytes_scanned=0,
        sequence=0,
        attempts=0,
        status=LegacyViewOverrideStatus.DRAFT,
    )


class LegacyViewOverrideRule(Protocol):
    """A rule a legacy view override must pass. Check returns its problems, or none."""

    def check(self, item: LegacyViewOverride) -> list[str]: ...


@dataclass
class LegacyViewOverrideCodePrefixRule:
    prefix: str

    def check(self, item: LegacyViewOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyViewOverrideBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LegacyViewOverride) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class LegacyViewOverridePinnedGuardRule:
    limit: float

    def check(self, item: LegacyViewOverride) -> list[str]:
        if item.pinned and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LegacyViewOverrideCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyViewOverride) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyViewOverrideScoreRangeRule:
    min: float
    max: float

    def check(self, item: LegacyViewOverride) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyViewOverrideRequiredCodeRule:
    message: str

    def check(self, item: LegacyViewOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyViewOverrideValidator:
    """Runs every rule of a legacy view override."""

    rules: list[LegacyViewOverrideRule]

    def validate(self, item: LegacyViewOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyViewOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyViewOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_view_override_validator() -> LegacyViewOverrideValidator:
    return LegacyViewOverrideValidator(
        rules=[LegacyViewOverrideCodePrefixRule(prefix="OPS"), LegacyViewOverrideBudgetRangeRule(min=2.8, max=2179.1), LegacyViewOverridePinnedGuardRule(limit=8.8), LegacyViewOverrideCreatedAtRangeRule(min=80, max=255), LegacyViewOverrideScoreRangeRule(min=9.6, max=581.5), LegacyViewOverrideRequiredCodeRule(message="legacy view override needs a value")],
    )


class LegacyViewOverrideStore(Protocol):
    """Keeps legacy view overrides by code."""

    def find(self, code: str) -> LegacyViewOverride | None: ...

    def save(self, item: LegacyViewOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyViewOverride]: ...


@dataclass
class MemoryLegacyViewOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyViewOverride]
    order: list[str]

    def find(self, code: str) -> LegacyViewOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyViewOverride) -> None:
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

    def list(self) -> list[LegacyViewOverride]:
        out: list[LegacyViewOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_view_override_store() -> LegacyViewOverrideStore:
    return MemoryLegacyViewOverrideStore(items={}, order=[])


@dataclass
class CachedLegacyViewOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyViewOverrideStore
    entries: dict[str, LegacyViewOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyViewOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyViewOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyViewOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyViewOverride]:
        return self.inner.list()


def new_cached_legacy_view_override_store(
    inner: MemoryLegacyViewOverrideStore,
    ttl: int,
    clock: Clock,
) -> LegacyViewOverrideStore:
    return CachedLegacyViewOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyViewOverrideQuery:
    """Selects legacy view overrides. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyViewOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyViewOverride]) -> list[LegacyViewOverride]:
        matched: list[LegacyViewOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_view_overrides(
    store: LegacyViewOverrideStore,
    query: LegacyViewOverrideQuery,
) -> list[LegacyViewOverride]:
    return query.apply(store.list())


class LegacyViewOverrideModifier(Protocol):
    """One step of the legacy view override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyViewOverride, value: float) -> float: ...


@dataclass
class CapLegacyViewOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyViewOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyViewOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyViewOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyViewOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyViewOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyViewOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyViewOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyViewOverrideAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: LegacyViewOverride, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class NameLegacyViewOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyViewOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyViewOverrideEngine:
    """Runs the legacy view override steps in order and keeps a trace of each."""

    steps: list[LegacyViewOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyViewOverride) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[LegacyViewOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_view_override_engine() -> LegacyViewOverrideEngine:
    return LegacyViewOverrideEngine(
        steps=[CapLegacyViewOverrideAdjuster(cap=2482.0), RoundingLegacyViewOverrideAdjuster(step=0.05), TieredLegacyViewOverrideAdjuster(bounds=[1412.0, 5100.0], rates=[1.03, 0.81]), MinimumLegacyViewOverrideAdjuster(minimum=3.4), LegacyViewOverrideAttemptsOffsetAdjuster(weight=1.64), NameLegacyViewOverrideAdjuster(factors={"central": 0.71, "retail": 0.77})],
        trace=[],
        floor=1.3,
        ceiling=48605.4,
    )


@dataclass
class LegacyViewOverrideView:
    """How screens and exports show a legacy view override."""

    code: str
    name_text: str
    score: str
    pinned_text: str
    revision: str
    created_at: str
    budget: str
    limit: str
    bytes_scanned: str
    sequence: str
    attempts: str
    status_label: str


def to_legacy_view_override_view(item: LegacyViewOverride) -> LegacyViewOverrideView:
    return LegacyViewOverrideView(
        code=truncate(item.code, 40),
        name_text=item.name,
        score=format(item.score, ".2f"),
        pinned_text=f"{item.pinned}",
        revision=str(item.revision),
        created_at=str(item.created_at),
        budget=format(item.budget, ".2f"),
        limit=str(item.limit),
        bytes_scanned=str(item.bytes_scanned),
        sequence=str(item.sequence),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_view_override_views(items: list[LegacyViewOverride]) -> list[LegacyViewOverrideView]:
    views: list[LegacyViewOverrideView] = []
    for item in items:
        views.append(to_legacy_view_override_view(item))
    return views


def sum_legacy_view_override_view(view: LegacyViewOverrideView) -> float:
    parsed_score = float(view.score)
    parsed_revision = int(view.revision)
    parsed_created_at = int(view.created_at)
    return parsed_score + float(parsed_revision) + float(parsed_created_at)


@dataclass
class LegacyViewOverrideReport:
    """Totals of legacy view overrides by name."""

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


def build_legacy_view_override_report(
    title: str,
    items: list[LegacyViewOverride],
    clock: Clock,
) -> LegacyViewOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyViewOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_view_override_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_legacy_view_override_code(code: str) -> str:
    """Puts a legacy view override code in its canonical LVO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LVO-"):
        return clean
    return f"LVO-{clean.replace(' ', '-')}"


def summarize_tiered_measure_slots_for_override(items: list[TieredMeasureSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_view_overrides_from_slot(items: list[TieredMeasureSlot]) -> list[LegacyViewOverride]:
    out: list[LegacyViewOverride] = []
    for item in items:
        derived = new_legacy_view_override(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_legacy_view_override(item: LegacyViewOverride) -> str:
    return normalize_primary_measure_segment_code(item.code)
