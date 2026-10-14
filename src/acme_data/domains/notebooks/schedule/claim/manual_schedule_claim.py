"""Manual schedule claims: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_threshold.parameter_entry import ParameterEntry
from acme_data.domains.notebooks.parameter.parameter_threshold.weighted_parameter_threshold import (
    normalize_weighted_parameter_threshold_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualScheduleClaimStatus(StrEnum):
    """Where a manual schedule claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualScheduleClaim:
    """The record of a manual schedule claim and its current status."""

    code: str
    name: str
    drift: float
    margin: float
    accuracy: float
    label: str
    duration_minutes: int
    priority: int
    pinned: bool
    category: str
    status: ManualScheduleClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualScheduleClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualScheduleClaimStatus) -> bool:
        match self.status:
            case ManualScheduleClaimStatus.NEW:
                match next_:
                    case ManualScheduleClaimStatus.FAILED:
                        return True
                return False
            case ManualScheduleClaimStatus.QUEUED:
                return next_ == ManualScheduleClaimStatus.RUNNING or next_ == ManualScheduleClaimStatus.DONE
            case ManualScheduleClaimStatus.RUNNING:
                match next_:
                    case ManualScheduleClaimStatus.DONE:
                        return True
                return False
            case ManualScheduleClaimStatus.DONE:
                return next_ == ManualScheduleClaimStatus.FAILED
        return False

    def move_to(self, next_: ManualScheduleClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schedule claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual schedule claim'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.accuracy * self.margin, 2)

    def copy(self) -> ManualScheduleClaim:
        return ManualScheduleClaim(
            code=self.code,
            name=self.name,
            drift=self.drift,
            margin=self.margin,
            accuracy=self.accuracy,
            label=self.label,
            duration_minutes=self.duration_minutes,
            priority=self.priority,
            pinned=self.pinned,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_schedule_claim(code: str, name: str) -> ManualScheduleClaim:
    """Starts a manual schedule claim in status new."""
    return ManualScheduleClaim(
        code=code,
        name=name,
        drift=0.0,
        margin=0.0,
        accuracy=0.0,
        label="",
        duration_minutes=0,
        priority=0,
        pinned=False,
        category="",
        status=ManualScheduleClaimStatus.NEW,
    )


class ManualScheduleClaimRule(Protocol):
    """A rule a manual schedule claim must pass. Check returns its problems, or none."""

    def check(self, item: ManualScheduleClaim) -> list[str]: ...


@dataclass
class ManualScheduleClaimRequiredCodeRule:
    message: str

    def check(self, item: ManualScheduleClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualScheduleClaimCodePrefixRule:
    prefix: str

    def check(self, item: ManualScheduleClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualScheduleClaimAllowedNameRule:
    allowed: list[str]

    def check(self, item: ManualScheduleClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class ManualScheduleClaimValidator:
    """Runs every rule of a manual schedule claim."""

    rules: list[ManualScheduleClaimRule]

    def validate(self, item: ManualScheduleClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualScheduleClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualScheduleClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_schedule_claim_validator() -> ManualScheduleClaimValidator:
    return ManualScheduleClaimValidator(
        rules=[ManualScheduleClaimRequiredCodeRule(message="manual schedule claim needs this field"), ManualScheduleClaimCodePrefixRule(prefix="REF"), ManualScheduleClaimAllowedNameRule(allowed=["pending"])],
    )


class ManualScheduleClaimStore(Protocol):
    """Keeps manual schedule claims by code."""

    def find(self, code: str) -> ManualScheduleClaim | None: ...

    def save(self, item: ManualScheduleClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualScheduleClaim]: ...


@dataclass
class MemoryManualScheduleClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualScheduleClaim]
    order: list[str]

    def find(self, code: str) -> ManualScheduleClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualScheduleClaim) -> None:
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

    def list(self) -> list[ManualScheduleClaim]:
        out: list[ManualScheduleClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_schedule_claim_store() -> ManualScheduleClaimStore:
    return MemoryManualScheduleClaimStore(items={}, order=[])


@dataclass
class CachedManualScheduleClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualScheduleClaimStore
    entries: dict[str, ManualScheduleClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualScheduleClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualScheduleClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualScheduleClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualScheduleClaim]:
        return self.inner.list()


def new_cached_manual_schedule_claim_store(
    inner: MemoryManualScheduleClaimStore,
    ttl: int,
    clock: Clock,
) -> ManualScheduleClaimStore:
    return CachedManualScheduleClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualScheduleClaimQuery:
    """Selects manual schedule claims. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualScheduleClaim) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualScheduleClaim]) -> list[ManualScheduleClaim]:
        matched: list[ManualScheduleClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_schedule_claims(
    store: ManualScheduleClaimStore,
    query: ManualScheduleClaimQuery,
) -> list[ManualScheduleClaim]:
    return query.apply(store.list())


class ManualScheduleClaimAdjuster(Protocol):
    """One step of the manual schedule claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualScheduleClaim, value: float) -> float: ...


@dataclass
class CapManualScheduleClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualScheduleClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryManualScheduleClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ManualScheduleClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualScheduleClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualScheduleClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedManualScheduleClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualScheduleClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualScheduleClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualScheduleClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualScheduleClaimEngine:
    """Runs the manual schedule claim steps in order and keeps a trace of each."""

    steps: list[ManualScheduleClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualScheduleClaim) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ManualScheduleClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_schedule_claim_engine(flags: Registry) -> ManualScheduleClaimEngine:
    return ManualScheduleClaimEngine(
        steps=[CapManualScheduleClaimAdjuster(cap=31240.0), CategoryManualScheduleClaimAdjuster(factors={"retail": 0.85, "west": 1.08}), RoundingManualScheduleClaimAdjuster(step=0.05), FlaggedManualScheduleClaimAdjuster(flags=flags, flag="manual-schedule-claim-legacy", percent=8.5), PercentManualScheduleClaimAdjuster(percent=-25.0)],
        trace=[],
        floor=4.7,
        ceiling=61178.3,
    )


@dataclass
class ManualScheduleClaimReport:
    """Totals of manual schedule claims by category."""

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


def build_manual_schedule_claim_report(
    title: str,
    items: list[ManualScheduleClaim],
    clock: Clock,
) -> ManualScheduleClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualScheduleClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualScheduleClaimManager:
    """Moves manual schedule claims through their life cycle and keeps a journal of what it did."""

    store: ManualScheduleClaimStore
    validator: ManualScheduleClaimValidator
    clock: Clock
    journal: list[str]
    engine: ManualScheduleClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schedule claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualScheduleClaimStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schedule claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualScheduleClaimStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schedule claim {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_manual_schedule_claim_manager(
    store: ManualScheduleClaimStore,
    clock: Clock,
    flags: Registry,
) -> ManualScheduleClaimManager:
    return ManualScheduleClaimManager(
        store=store,
        validator=default_manual_schedule_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_schedule_claim_engine(flags),
    )


def normalize_manual_schedule_claim_code(code: str) -> str:
    """Puts a manual schedule claim code in its canonical MSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSC-"):
        return clean
    return f"MSC-{clean.replace(' ', '-')}"


def classify_manual_schedule_claim(score: float) -> str:
    """Names the band a manual schedule claim score falls in."""
    if score < 8.8:
        return "medium"
    if score < 30.3:
        return "minimal"
    if score < 90.4:
        return "elevated"
    if score < 92.8:
        return "low"
    return "high"


def manual_schedule_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91503.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91503.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_parameter_entries_for_claim(items: list[ParameterEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_manual_schedule_claims_from_entry(items: list[ParameterEntry]) -> list[ManualScheduleClaim]:
    out: list[ManualScheduleClaim] = []
    for item in items:
        derived = new_manual_schedule_claim(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_manual_schedule_claim(item: ManualScheduleClaim) -> str:
    return normalize_weighted_parameter_threshold_code(item.code)
