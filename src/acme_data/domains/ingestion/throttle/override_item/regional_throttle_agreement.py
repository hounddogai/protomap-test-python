"""Regional throttle agreements: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalThrottleAgreementStatus(StrEnum):
    """Where a regional throttle agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalThrottleAgreement:
    """The record of a regional throttle agreement and its current status."""

    code: str
    name: str
    dataset_id: str
    unit: str
    minimum: float
    drift: float
    freshness_hours: int
    owner_id: str
    status: RegionalThrottleAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalThrottleAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalThrottleAgreementStatus) -> bool:
        match self.status:
            case RegionalThrottleAgreementStatus.NEW:
                return next_ == RegionalThrottleAgreementStatus.RUNNING
            case RegionalThrottleAgreementStatus.QUEUED:
                match next_:
                    case RegionalThrottleAgreementStatus.DONE:
                        return True
                return False
            case RegionalThrottleAgreementStatus.RUNNING:
                match next_:
                    case RegionalThrottleAgreementStatus.DONE:
                        return True
                return False
            case RegionalThrottleAgreementStatus.DONE:
                return next_ == RegionalThrottleAgreementStatus.FAILED
        return False

    def move_to(self, next_: RegionalThrottleAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional throttle agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(self.drift - float(self.freshness_hours), 2)

    def copy(self) -> RegionalThrottleAgreement:
        return RegionalThrottleAgreement(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            unit=self.unit,
            minimum=self.minimum,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_throttle_agreement(code: str, name: str) -> RegionalThrottleAgreement:
    """Starts a regional throttle agreement in status new."""
    return RegionalThrottleAgreement(
        code=code,
        name=name,
        dataset_id="",
        unit="",
        minimum=0.0,
        drift=0.0,
        freshness_hours=0,
        owner_id="",
        status=RegionalThrottleAgreementStatus.NEW,
    )


class RegionalThrottleAgreementRule(Protocol):
    """A rule a regional throttle agreement must pass. Check returns its problems, or none."""

    def check(self, item: RegionalThrottleAgreement) -> list[str]: ...


@dataclass
class RegionalThrottleAgreementDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalThrottleAgreement) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalThrottleAgreementAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: RegionalThrottleAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is duplicated"]
        return []


@dataclass
class RegionalThrottleAgreementRequiredUnitRule:
    message: str

    def check(self, item: RegionalThrottleAgreement) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalThrottleAgreementMinimumRangeRule:
    min: float
    max: float

    def check(self, item: RegionalThrottleAgreement) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class RegionalThrottleAgreementRequiredDatasetIdRule:
    message: str

    def check(self, item: RegionalThrottleAgreement) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalThrottleAgreementValidator:
    """Runs every rule of a regional throttle agreement."""

    rules: list[RegionalThrottleAgreementRule]

    def validate(self, item: RegionalThrottleAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalThrottleAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalThrottleAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_throttle_agreement_validator() -> RegionalThrottleAgreementValidator:
    return RegionalThrottleAgreementValidator(
        rules=[RegionalThrottleAgreementDatasetIdLengthRule(max_length=255), RegionalThrottleAgreementAllowedOwnerIdRule(allowed=["capped", "legacy", "tiered"]), RegionalThrottleAgreementRequiredUnitRule(message="regional throttle agreement needs a value"), RegionalThrottleAgreementMinimumRangeRule(min=3.6, max=1031.3), RegionalThrottleAgreementRequiredDatasetIdRule(message="regional throttle agreement needs a value")],
    )


class RegionalThrottleAgreementStore(Protocol):
    """Keeps regional throttle agreements by code."""

    def find(self, code: str) -> RegionalThrottleAgreement | None: ...

    def save(self, item: RegionalThrottleAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalThrottleAgreement]: ...


@dataclass
class MemoryRegionalThrottleAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalThrottleAgreement]
    order: list[str]

    def find(self, code: str) -> RegionalThrottleAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalThrottleAgreement) -> None:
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

    def list(self) -> list[RegionalThrottleAgreement]:
        out: list[RegionalThrottleAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_throttle_agreement_store() -> RegionalThrottleAgreementStore:
    return MemoryRegionalThrottleAgreementStore(items={}, order=[])


@dataclass
class CachedRegionalThrottleAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalThrottleAgreementStore
    entries: dict[str, RegionalThrottleAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalThrottleAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalThrottleAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalThrottleAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalThrottleAgreement]:
        return self.inner.list()


def new_cached_regional_throttle_agreement_store(
    inner: MemoryRegionalThrottleAgreementStore,
    ttl: int,
    clock: Clock,
) -> RegionalThrottleAgreementStore:
    return CachedRegionalThrottleAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalThrottleAgreementQuery:
    """Selects regional throttle agreements. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalThrottleAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalThrottleAgreement]) -> list[RegionalThrottleAgreement]:
        matched: list[RegionalThrottleAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_throttle_agreements(
    store: RegionalThrottleAgreementStore,
    query: RegionalThrottleAgreementQuery,
) -> list[RegionalThrottleAgreement]:
    return query.apply(store.list())


@dataclass
class RegionalThrottleAgreementReport:
    """Totals of regional throttle agreements by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_regional_throttle_agreement_report(
    title: str,
    items: list[RegionalThrottleAgreement],
    clock: Clock,
) -> RegionalThrottleAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalThrottleAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_throttle_agreement_code(code: str) -> str:
    """Puts a regional throttle agreement code in its canonical RTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTA-"):
        return clean
    return f"RTA-{clean.replace(' ', '-')}"


def regional_throttle_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_throttle_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def regional_throttle_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
