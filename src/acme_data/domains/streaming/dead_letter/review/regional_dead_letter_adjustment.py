"""Regional dead letter adjustments: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalDeadLetterAdjustmentStatus(StrEnum):
    """Where a regional dead letter adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalDeadLetterAdjustment:
    """A regional dead letter adjustment as the dead letter team keeps it."""

    code: str
    label: str
    grace_days: int
    feature_name: str
    segment: str
    status: RegionalDeadLetterAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDeadLetterAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalDeadLetterAdjustmentStatus) -> bool:
        match self.status:
            case RegionalDeadLetterAdjustmentStatus.IDLE:
                match next_:
                    case RegionalDeadLetterAdjustmentStatus.WARMING:
                        return True
                return False
            case RegionalDeadLetterAdjustmentStatus.WARMING:
                return next_ == RegionalDeadLetterAdjustmentStatus.READY
            case RegionalDeadLetterAdjustmentStatus.READY:
                return next_ == RegionalDeadLetterAdjustmentStatus.DRAINING
            case RegionalDeadLetterAdjustmentStatus.DRAINING:
                return next_ == RegionalDeadLetterAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: RegionalDeadLetterAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional dead letter adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> RegionalDeadLetterAdjustment:
        return RegionalDeadLetterAdjustment(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            feature_name=self.feature_name,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_dead_letter_adjustment(code: str, label: str) -> RegionalDeadLetterAdjustment:
    """Starts a regional dead letter adjustment in status idle."""
    return RegionalDeadLetterAdjustment(
        code=code,
        label=label,
        grace_days=0,
        feature_name="",
        segment="",
        status=RegionalDeadLetterAdjustmentStatus.IDLE,
    )


class RegionalDeadLetterAdjustmentRule(Protocol):
    """A rule a regional dead letter adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDeadLetterAdjustment) -> list[str]: ...


@dataclass
class RegionalDeadLetterAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: RegionalDeadLetterAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDeadLetterAdjustmentFeatureNameLengthRule:
    max_length: int

    def check(self, item: RegionalDeadLetterAdjustment) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDeadLetterAdjustmentGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: RegionalDeadLetterAdjustment) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalDeadLetterAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: RegionalDeadLetterAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalDeadLetterAdjustmentValidator:
    """Runs every rule of a regional dead letter adjustment."""

    rules: list[RegionalDeadLetterAdjustmentRule]

    def validate(self, item: RegionalDeadLetterAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalDeadLetterAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDeadLetterAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_dead_letter_adjustment_validator() -> RegionalDeadLetterAdjustmentValidator:
    return RegionalDeadLetterAdjustmentValidator(
        rules=[RegionalDeadLetterAdjustmentRequiredCodeRule(message="regional dead letter adjustment needs a value"), RegionalDeadLetterAdjustmentFeatureNameLengthRule(max_length=86400), RegionalDeadLetterAdjustmentGraceDaysRangeRule(min=16, max=16), RegionalDeadLetterAdjustmentCodePrefixRule(prefix="ACM")],
    )


class RegionalDeadLetterAdjustmentStore(Protocol):
    """Keeps regional dead letter adjustments by code."""

    def find(self, code: str) -> RegionalDeadLetterAdjustment | None: ...

    def save(self, item: RegionalDeadLetterAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDeadLetterAdjustment]: ...


@dataclass
class MemoryRegionalDeadLetterAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDeadLetterAdjustment]
    order: list[str]

    def find(self, code: str) -> RegionalDeadLetterAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDeadLetterAdjustment) -> None:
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

    def list(self) -> list[RegionalDeadLetterAdjustment]:
        out: list[RegionalDeadLetterAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_dead_letter_adjustment_store() -> RegionalDeadLetterAdjustmentStore:
    return MemoryRegionalDeadLetterAdjustmentStore(items={}, order=[])


@dataclass
class CachedRegionalDeadLetterAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDeadLetterAdjustmentStore
    entries: dict[str, RegionalDeadLetterAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDeadLetterAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDeadLetterAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDeadLetterAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDeadLetterAdjustment]:
        return self.inner.list()


def new_cached_regional_dead_letter_adjustment_store(
    inner: MemoryRegionalDeadLetterAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalDeadLetterAdjustmentStore:
    return CachedRegionalDeadLetterAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDeadLetterAdjustmentQuery:
    """Selects regional dead letter adjustments. Empty fields match all."""

    segment: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDeadLetterAdjustment) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDeadLetterAdjustment]) -> list[RegionalDeadLetterAdjustment]:
        matched: list[RegionalDeadLetterAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_dead_letter_adjustments(
    store: RegionalDeadLetterAdjustmentStore,
    query: RegionalDeadLetterAdjustmentQuery,
) -> list[RegionalDeadLetterAdjustment]:
    return query.apply(store.list())


@dataclass
class RegionalDeadLetterAdjustmentService:
    """Moves regional dead letter adjustments through their life cycle and keeps a journal of what it did."""

    store: RegionalDeadLetterAdjustmentStore
    validator: RegionalDeadLetterAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dead letter adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalDeadLetterAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional dead letter adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalDeadLetterAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_regional_dead_letter_adjustment_service(
    store: RegionalDeadLetterAdjustmentStore,
    clock: Clock,
) -> RegionalDeadLetterAdjustmentService:
    return RegionalDeadLetterAdjustmentService(
        store=store,
        validator=default_regional_dead_letter_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def regional_dead_letter_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4343.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4343.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_regional_dead_letter_adjustment(score: float) -> str:
    """Names the band a regional dead letter adjustment score falls in."""
    if score < 2.7:
        return "high"
    if score < 28.7:
        return "critical"
    if score < 37.6:
        return "ok"
    if score < 92.4:
        return "minimal"
    return "watch"


def probe_regional_dead_letter_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-dead-letter-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_dead_letter_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
