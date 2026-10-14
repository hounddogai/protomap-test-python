"""Consent targets: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.profile.audit_ledger import classify_audit_ledger
from acme_data.domains.governance.audit.profile.audit_segment import AuditSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ConsentTargetStatus(StrEnum):
    """Where a consent target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsentTarget:
    """A consent target. Its code is unique within a tenant."""

    code: str
    title: str
    priority: int
    capacity: int
    revision: int
    status: ConsentTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsentTargetStatus) -> bool:
        match self.status:
            case ConsentTargetStatus.IDLE:
                return next_ == ConsentTargetStatus.STOPPED
            case ConsentTargetStatus.WARMING:
                match next_:
                    case ConsentTargetStatus.DRAINING:
                        return True
                return False
            case ConsentTargetStatus.READY:
                return next_ == ConsentTargetStatus.DRAINING or next_ == ConsentTargetStatus.STOPPED
            case ConsentTargetStatus.DRAINING:
                match next_:
                    case ConsentTargetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.priority) - float(self.capacity), 2)

    def copy(self) -> ConsentTarget:
        return ConsentTarget(
            code=self.code,
            title=self.title,
            priority=self.priority,
            capacity=self.capacity,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consent_target(code: str, title: str) -> ConsentTarget:
    """Starts a consent target in status idle."""
    return ConsentTarget(
        code=code,
        title=title,
        priority=0,
        capacity=0,
        revision=0,
        status=ConsentTargetStatus.IDLE,
    )


class ConsentTargetRule(Protocol):
    """A rule a consent target must pass. Check returns its problems, or none."""

    def check(self, item: ConsentTarget) -> list[str]: ...


@dataclass
class ConsentTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConsentTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ConsentTargetRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ConsentTarget) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentTargetTitleLengthRule:
    max_length: int

    def check(self, item: ConsentTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentTargetRequiredTitleRule:
    message: str

    def check(self, item: ConsentTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentTargetCodePrefixRule:
    prefix: str

    def check(self, item: ConsentTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentTargetRequiredCodeRule:
    message: str

    def check(self, item: ConsentTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentTargetValidator:
    """Runs every rule of a consent target."""

    rules: list[ConsentTargetRule]

    def validate(self, item: ConsentTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_target_validator() -> ConsentTargetValidator:
    return ConsentTargetValidator(
        rules=[ConsentTargetAllowedCodeRule(allowed=["capped", "adaptive", "global"]), ConsentTargetRevisionRangeRule(min=64, max=1000), ConsentTargetTitleLengthRule(max_length=3600), ConsentTargetRequiredTitleRule(message="consent target needs a value"), ConsentTargetCodePrefixRule(prefix="REF"), ConsentTargetRequiredCodeRule(message="consent target needs an entry")],
    )


class ConsentTargetStore(Protocol):
    """Keeps consent targets by code."""

    def find(self, code: str) -> ConsentTarget | None: ...

    def save(self, item: ConsentTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentTarget]: ...


@dataclass
class MemoryConsentTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentTarget]
    order: list[str]

    def find(self, code: str) -> ConsentTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentTarget) -> None:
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

    def list(self) -> list[ConsentTarget]:
        out: list[ConsentTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_target_store() -> ConsentTargetStore:
    return MemoryConsentTargetStore(items={}, order=[])


@dataclass
class CachedConsentTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentTargetStore
    entries: dict[str, ConsentTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentTarget]:
        return self.inner.list()


def new_cached_consent_target_store(inner: MemoryConsentTargetStore, ttl: int, clock: Clock) -> ConsentTargetStore:
    return CachedConsentTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentTargetQuery:
    """Selects consent targets. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentTarget]) -> list[ConsentTarget]:
        matched: list[ConsentTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_targets(store: ConsentTargetStore, query: ConsentTargetQuery) -> list[ConsentTarget]:
    return query.apply(store.list())


class ConsentTargetModifier(Protocol):
    """One step of the consent target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentTarget, value: float) -> float: ...


@dataclass
class CapConsentTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedConsentTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentTargetRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ConsentTarget, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class ConsentTargetEngine:
    """Runs the consent target steps in order and keeps a trace of each."""

    steps: list[ConsentTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsentTarget) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ConsentTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consent_target_engine(flags: Registry) -> ConsentTargetEngine:
    return ConsentTargetEngine(
        steps=[CapConsentTargetAdjuster(cap=14071.0), FlaggedConsentTargetAdjuster(flags=flags, flag="consent-target-seasonal", percent=3.2), ConsentTargetRevisionOffsetAdjuster(weight=0.4)],
        trace=[],
        floor=4.1,
        ceiling=33848.9,
    )


@dataclass
class ConsentTargetView:
    """How screens and exports show a consent target."""

    code: str
    title: str
    priority: str
    capacity: str
    revision: str
    status_label: str


def to_consent_target_view(item: ConsentTarget) -> ConsentTargetView:
    return ConsentTargetView(
        code=truncate(item.code, 40),
        title=item.title,
        priority=str(item.priority),
        capacity=str(item.capacity),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_consent_target_views(items: list[ConsentTarget]) -> list[ConsentTargetView]:
    views: list[ConsentTargetView] = []
    for item in items:
        views.append(to_consent_target_view(item))
    return views


def sum_consent_target_view(view: ConsentTargetView) -> float:
    parsed_priority = int(view.priority)
    parsed_capacity = int(view.capacity)
    parsed_revision = int(view.revision)
    return float(parsed_priority) + float(parsed_capacity) + float(parsed_revision)


@dataclass
class ConsentTargetService:
    """Moves consent targets through their life cycle and keeps a journal of what it did."""

    store: ConsentTargetStore
    validator: ConsentTargetValidator
    clock: Clock
    journal: list[str]
    engine: ConsentTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentTargetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent target {code} not found")
        result = self.engine.evaluate(item)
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


def new_consent_target_service(store: ConsentTargetStore, clock: Clock, flags: Registry) -> ConsentTargetService:
    return ConsentTargetService(
        store=store,
        validator=default_consent_target_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_target_engine(flags),
    )


def consent_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def consent_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_audit_segments_for_target(items: list[AuditSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_consent_targets_from_segment(items: list[AuditSegment]) -> list[ConsentTarget]:
    out: list[ConsentTarget] = []
    for item in items:
        derived = new_consent_target(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_consent_target(item: ConsentTarget) -> str:
    return classify_audit_ledger(item.weighted_value())
