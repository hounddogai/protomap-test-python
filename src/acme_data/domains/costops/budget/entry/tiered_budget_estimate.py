"""Tiered budget estimates: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredBudgetEstimateStatus(StrEnum):
    """Where a tiered budget estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredBudgetEstimate:
    """The record of a tiered budget estimate and its current status."""

    code: str
    title: str
    minimum: float
    summary: str
    timezone: str
    bytes_scanned: int
    duration_minutes: int
    contact_email: str
    description: str
    status: TieredBudgetEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBudgetEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredBudgetEstimateStatus) -> bool:
        match self.status:
            case TieredBudgetEstimateStatus.REQUESTED:
                return next_ == TieredBudgetEstimateStatus.GRANTED
            case TieredBudgetEstimateStatus.GRANTED:
                match next_:
                    case TieredBudgetEstimateStatus.EXPIRED:
                        return True
                return False
            case TieredBudgetEstimateStatus.REVOKED:
                match next_:
                    case TieredBudgetEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredBudgetEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered budget estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(self.minimum * float(self.bytes_scanned), 2)

    def copy(self) -> TieredBudgetEstimate:
        return TieredBudgetEstimate(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            summary=self.summary,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            duration_minutes=self.duration_minutes,
            contact_email=self.contact_email,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_budget_estimate(code: str, title: str) -> TieredBudgetEstimate:
    """Starts a tiered budget estimate in status requested."""
    return TieredBudgetEstimate(
        code=code,
        title=title,
        minimum=0.0,
        summary="",
        timezone="",
        bytes_scanned=0,
        duration_minutes=0,
        contact_email="",
        description="",
        status=TieredBudgetEstimateStatus.REQUESTED,
    )


class TieredBudgetEstimateRule(Protocol):
    """A rule a tiered budget estimate must pass. Check returns its problems, or none."""

    def check(self, item: TieredBudgetEstimate) -> list[str]: ...


@dataclass
class TieredBudgetEstimateBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TieredBudgetEstimate) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class TieredBudgetEstimateRequiredSummaryRule:
    message: str

    def check(self, item: TieredBudgetEstimate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBudgetEstimateDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: TieredBudgetEstimate) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredBudgetEstimateValidator:
    """Runs every rule of a tiered budget estimate."""

    rules: list[TieredBudgetEstimateRule]

    def validate(self, item: TieredBudgetEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredBudgetEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredBudgetEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_budget_estimate_validator() -> TieredBudgetEstimateValidator:
    return TieredBudgetEstimateValidator(
        rules=[TieredBudgetEstimateBytesScannedRangeRule(min=32, max=3600), TieredBudgetEstimateRequiredSummaryRule(message="tiered budget estimate needs an entry"), TieredBudgetEstimateDurationMinutesRangeRule(min=32, max=1000)],
    )


class TieredBudgetEstimateStore(Protocol):
    """Keeps tiered budget estimates by code."""

    def find(self, code: str) -> TieredBudgetEstimate | None: ...

    def save(self, item: TieredBudgetEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredBudgetEstimate]: ...


@dataclass
class MemoryTieredBudgetEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredBudgetEstimate]
    order: list[str]

    def find(self, code: str) -> TieredBudgetEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredBudgetEstimate) -> None:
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

    def list(self) -> list[TieredBudgetEstimate]:
        out: list[TieredBudgetEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_budget_estimate_store() -> TieredBudgetEstimateStore:
    return MemoryTieredBudgetEstimateStore(items={}, order=[])


@dataclass
class CachedTieredBudgetEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredBudgetEstimateStore
    entries: dict[str, TieredBudgetEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredBudgetEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredBudgetEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredBudgetEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredBudgetEstimate]:
        return self.inner.list()


def new_cached_tiered_budget_estimate_store(
    inner: MemoryTieredBudgetEstimateStore,
    ttl: int,
    clock: Clock,
) -> TieredBudgetEstimateStore:
    return CachedTieredBudgetEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredBudgetEstimateQuery:
    """Selects tiered budget estimates. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredBudgetEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredBudgetEstimate]) -> list[TieredBudgetEstimate]:
        matched: list[TieredBudgetEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_budget_estimates(
    store: TieredBudgetEstimateStore,
    query: TieredBudgetEstimateQuery,
) -> list[TieredBudgetEstimate]:
    return query.apply(store.list())


@dataclass
class TieredBudgetEstimateDesk:
    """Moves tiered budget estimates through their life cycle and keeps a journal of what it did."""

    store: TieredBudgetEstimateStore
    validator: TieredBudgetEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered budget estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredBudgetEstimateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered budget estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredBudgetEstimateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_tiered_budget_estimate_desk(store: TieredBudgetEstimateStore, clock: Clock) -> TieredBudgetEstimateDesk:
    return TieredBudgetEstimateDesk(
        store=store,
        validator=default_tiered_budget_estimate_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_budget_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tiered_budget_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-budget-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tiered_budget_estimate_code(code: str) -> str:
    """Puts a tiered budget estimate code in its canonical TBE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TBE-"):
        return clean
    return f"TBE-{clean.replace(' ', '-')}"


def classify_tiered_budget_estimate(score: float) -> str:
    """Names the band a tiered budget estimate score falls in."""
    if score < 43.5:
        return "elevated"
    if score < 46.1:
        return "critical"
    return "minimal"
