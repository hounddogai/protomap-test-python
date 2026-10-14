"""Export tiers: the record, its validation rules, stores, calculation, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.milestone.fallback_export_milestone import FallbackExportMilestone
from acme_data.domains.notebooks.export_item.milestone.rolling_export_snapshot import (
    normalize_rolling_export_snapshot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExportTierStatus(StrEnum):
    """Where a export tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExportTier:
    """One export tier, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    created_at: int
    null_ratio: float
    status: ExportTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExportTierStatus) -> bool:
        match self.status:
            case ExportTierStatus.PROPOSED:
                match next_:
                    case ExportTierStatus.REJECTED:
                        return True
                return False
            case ExportTierStatus.APPROVED:
                return next_ == ExportTierStatus.REJECTED
            case ExportTierStatus.REJECTED:
                return next_ == ExportTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExportTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.null_ratio + float(self.created_at), 2)

    def copy(self) -> ExportTier:
        return ExportTier(
            code=self.code,
            title=self.title,
            notes=self.notes,
            created_at=self.created_at,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_export_tier(code: str, title: str) -> ExportTier:
    """Starts a export tier in status proposed."""
    return ExportTier(
        code=code,
        title=title,
        notes="",
        created_at=0,
        null_ratio=0.0,
        status=ExportTierStatus.PROPOSED,
    )


class ExportTierRule(Protocol):
    """A rule a export tier must pass. Check returns its problems, or none."""

    def check(self, item: ExportTier) -> list[str]: ...


@dataclass
class ExportTierCodePrefixRule:
    prefix: str

    def check(self, item: ExportTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportTierRequiredNotesRule:
    message: str

    def check(self, item: ExportTier) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportTierCodeLengthRule:
    max_length: int

    def check(self, item: ExportTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportTierNotesLengthRule:
    max_length: int

    def check(self, item: ExportTier) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportTierValidator:
    """Runs every rule of a export tier."""

    rules: list[ExportTierRule]

    def validate(self, item: ExportTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_tier_validator() -> ExportTierValidator:
    return ExportTierValidator(
        rules=[ExportTierCodePrefixRule(prefix="Q"), ExportTierRequiredNotesRule(message="export tier needs a value"), ExportTierCodeLengthRule(max_length=32), ExportTierNotesLengthRule(max_length=3600)],
    )


class ExportTierStore(Protocol):
    """Keeps export tiers by code."""

    def find(self, code: str) -> ExportTier | None: ...

    def save(self, item: ExportTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportTier]: ...


@dataclass
class MemoryExportTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportTier]
    order: list[str]

    def find(self, code: str) -> ExportTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportTier) -> None:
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

    def list(self) -> list[ExportTier]:
        out: list[ExportTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_tier_store() -> ExportTierStore:
    return MemoryExportTierStore(items={}, order=[])


@dataclass
class CachedExportTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportTierStore
    entries: dict[str, ExportTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportTier]:
        return self.inner.list()


def new_cached_export_tier_store(inner: MemoryExportTierStore, ttl: int, clock: Clock) -> ExportTierStore:
    return CachedExportTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportTierQuery:
    """Selects export tiers. Empty fields match all."""

    title: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportTier]) -> list[ExportTier]:
        matched: list[ExportTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_tiers(store: ExportTierStore, query: ExportTierQuery) -> list[ExportTier]:
    return query.apply(store.list())


class ExportTierModifier(Protocol):
    """One step of the export tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportTier, value: float) -> float: ...


@dataclass
class RoundingExportTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedExportTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleExportTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ExportTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExportTierEngine:
    """Runs the export tier steps in order and keeps a trace of each."""

    steps: list[ExportTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportTier) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ExportTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_tier_engine(flags: Registry) -> ExportTierEngine:
    return ExportTierEngine(
        steps=[RoundingExportTierAdjuster(step=5.0), FlaggedExportTierAdjuster(flags=flags, flag="export-tier-lenient", percent=-2.3), TitleExportTierAdjuster(factors={"central": 0.9, "online": 0.89, "retail": 1.0})],
        trace=[],
        floor=2.9,
        ceiling=74443.0,
    )


@dataclass
class ExportTierView:
    """How screens and exports show a export tier."""

    code: str
    title: str
    notes: str
    created_at: str
    null_ratio: str
    status_label: str


def to_export_tier_view(item: ExportTier) -> ExportTierView:
    return ExportTierView(
        code=item.code,
        title=item.title,
        notes=truncate(item.notes, 120),
        created_at=str(item.created_at),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_tier_views(items: list[ExportTier]) -> list[ExportTierView]:
    views: list[ExportTierView] = []
    for item in items:
        views.append(to_export_tier_view(item))
    return views


def sum_export_tier_view(view: ExportTierView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_created_at) + parsed_null_ratio


@dataclass
class ExportTierService:
    """Moves export tiers through their life cycle and keeps a journal of what it did."""

    store: ExportTierStore
    validator: ExportTierValidator
    clock: Clock
    journal: list[str]
    engine: ExportTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export tier {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_export_tier_service(store: ExportTierStore, clock: Clock, flags: Registry) -> ExportTierService:
    return ExportTierService(
        store=store,
        validator=default_export_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_export_tier_engine(flags),
    )


def export_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69230.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69230.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_export_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_export_tier_code(code: str) -> str:
    """Puts a export tier code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"


def classify_export_tier(score: float) -> str:
    """Names the band a export tier score falls in."""
    if score < 6.4:
        return "minimal"
    if score < 9.5:
        return "ok"
    return "medium"


def summarize_fallback_export_milestones_for_tier(items: list[FallbackExportMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_export_tiers_from_milestone(items: list[FallbackExportMilestone]) -> list[ExportTier]:
    out: list[ExportTier] = []
    for item in items:
        derived = new_export_tier(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_export_tier(item: ExportTier) -> str:
    return normalize_rolling_export_snapshot_code(item.code)
