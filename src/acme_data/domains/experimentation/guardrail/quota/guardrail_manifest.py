"""Guardrail manifests: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.notice.fallback_guardrail_notice import (
    normalize_fallback_guardrail_notice_code,
)
from acme_data.domains.experimentation.guardrail.notice.primary_guardrail_reservation import (
    PrimaryGuardrailReservation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailManifestStatus(StrEnum):
    """Where a guardrail manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GuardrailManifest:
    """A guardrail manifest as the guardrail team keeps it."""

    code: str
    title: str
    cost: float
    model_id: str
    owner_id: str
    external_ref: str
    approved: bool
    sequence: int
    capacity: int
    attempts: int
    status: GuardrailManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GuardrailManifestStatus) -> bool:
        match self.status:
            case GuardrailManifestStatus.OPEN:
                match next_:
                    case GuardrailManifestStatus.IN_REVIEW | GuardrailManifestStatus.REOPENED:
                        return True
                return False
            case GuardrailManifestStatus.IN_REVIEW:
                match next_:
                    case GuardrailManifestStatus.ARCHIVED:
                        return True
                return False
            case GuardrailManifestStatus.RESOLVED:
                return next_ == GuardrailManifestStatus.REOPENED or next_ == GuardrailManifestStatus.ARCHIVED
            case GuardrailManifestStatus.REOPENED:
                match next_:
                    case GuardrailManifestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(float(self.attempts) * self.cost, 2)

    def copy(self) -> GuardrailManifest:
        return GuardrailManifest(
            code=self.code,
            title=self.title,
            cost=self.cost,
            model_id=self.model_id,
            owner_id=self.owner_id,
            external_ref=self.external_ref,
            approved=self.approved,
            sequence=self.sequence,
            capacity=self.capacity,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_guardrail_manifest(code: str, title: str) -> GuardrailManifest:
    """Starts a guardrail manifest in status open."""
    return GuardrailManifest(
        code=code,
        title=title,
        cost=0.0,
        model_id="",
        owner_id="",
        external_ref="",
        approved=False,
        sequence=0,
        capacity=0,
        attempts=0,
        status=GuardrailManifestStatus.OPEN,
    )


class GuardrailManifestRule(Protocol):
    """A rule a guardrail manifest must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailManifest) -> list[str]: ...


@dataclass
class GuardrailManifestRequiredOwnerIdRule:
    message: str

    def check(self, item: GuardrailManifest) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailManifestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: GuardrailManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class GuardrailManifestOwnerIdLengthRule:
    max_length: int

    def check(self, item: GuardrailManifest) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailManifestValidator:
    """Runs every rule of a guardrail manifest."""

    rules: list[GuardrailManifestRule]

    def validate(self, item: GuardrailManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_manifest_validator() -> GuardrailManifestValidator:
    return GuardrailManifestValidator(
        rules=[GuardrailManifestRequiredOwnerIdRule(message="guardrail manifest needs this field"), GuardrailManifestAllowedTitleRule(allowed=["batched"]), GuardrailManifestOwnerIdLengthRule(max_length=3600)],
    )


class GuardrailManifestStore(Protocol):
    """Keeps guardrail manifests by code."""

    def find(self, code: str) -> GuardrailManifest | None: ...

    def save(self, item: GuardrailManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailManifest]: ...


@dataclass
class MemoryGuardrailManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailManifest]
    order: list[str]

    def find(self, code: str) -> GuardrailManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailManifest) -> None:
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

    def list(self) -> list[GuardrailManifest]:
        out: list[GuardrailManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_manifest_store() -> GuardrailManifestStore:
    return MemoryGuardrailManifestStore(items={}, order=[])


@dataclass
class CachedGuardrailManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailManifestStore
    entries: dict[str, GuardrailManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailManifest]:
        return self.inner.list()


def new_cached_guardrail_manifest_store(
    inner: MemoryGuardrailManifestStore,
    ttl: int,
    clock: Clock,
) -> GuardrailManifestStore:
    return CachedGuardrailManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailManifestQuery:
    """Selects guardrail manifests. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailManifest]) -> list[GuardrailManifest]:
        matched: list[GuardrailManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_manifests(
    store: GuardrailManifestStore,
    query: GuardrailManifestQuery,
) -> list[GuardrailManifest]:
    return query.apply(store.list())


class GuardrailManifestStep(Protocol):
    """One step of the guardrail manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailManifest, value: float) -> float: ...


@dataclass
class PercentGuardrailManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGuardrailManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedGuardrailManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGuardrailManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GuardrailManifestEngine:
    """Runs the guardrail manifest steps in order and keeps a trace of each."""

    steps: list[GuardrailManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GuardrailManifest) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[GuardrailManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_guardrail_manifest_engine(flags: Registry) -> GuardrailManifestEngine:
    return GuardrailManifestEngine(
        steps=[PercentGuardrailManifestAdjuster(percent=-22.5), RoundingGuardrailManifestAdjuster(step=0.5), FlaggedGuardrailManifestAdjuster(flags=flags, flag="guardrail-manifest-capped", percent=-5.5), MinimumGuardrailManifestAdjuster(minimum=47.2)],
        trace=[],
        floor=3.8,
        ceiling=88317.1,
    )


@dataclass
class GuardrailManifestReport:
    """Totals of guardrail manifests by title."""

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


def build_guardrail_manifest_report(
    title: str,
    items: list[GuardrailManifest],
    clock: Clock,
) -> GuardrailManifestReport:
    groups: dict[str, list[GuardrailManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return GuardrailManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailManifestService:
    """Moves guardrail manifests through their life cycle and keeps a journal of what it did."""

    store: GuardrailManifestStore
    validator: GuardrailManifestValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailManifestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailManifestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail manifest {code} not found")
        result = self.engine.evaluate(item)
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


def new_guardrail_manifest_service(
    store: GuardrailManifestStore,
    clock: Clock,
    flags: Registry,
) -> GuardrailManifestService:
    return GuardrailManifestService(
        store=store,
        validator=default_guardrail_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_manifest_engine(flags),
    )


def classify_guardrail_manifest(score: float) -> str:
    """Names the band a guardrail manifest score falls in."""
    if score < 38.5:
        return "medium"
    if score < 59.0:
        return "low"
    return "critical"


def guardrail_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50813.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50813.0:
            break
        spent += amount
        accepted += 1
    return accepted


def guardrail_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_guardrail_reservations_for_manifest(
    items: list[PrimaryGuardrailReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_guardrail_manifests_from_reservation(
    items: list[PrimaryGuardrailReservation],
) -> list[GuardrailManifest]:
    out: list[GuardrailManifest] = []
    for item in items:
        derived = new_guardrail_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def assign_guardrail_manifest(item: GuardrailManifest) -> str:
    return normalize_fallback_guardrail_notice_code(item.code)
