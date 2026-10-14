"""Regional rollback variances: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalRollbackVarianceStatus(StrEnum):
    """Where a regional rollback variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalRollbackVariance:
    """One regional rollback variance, with what the planners need to act on it."""

    code: str
    label: str
    floor_value: float
    capacity: int
    notes: str
    partition: str
    discount: float
    country: str
    freshness_hours: int
    retries: int
    status: RegionalRollbackVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRollbackVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalRollbackVarianceStatus) -> bool:
        match self.status:
            case RegionalRollbackVarianceStatus.NEW:
                return next_ == RegionalRollbackVarianceStatus.RUNNING or next_ == RegionalRollbackVarianceStatus.DONE
            case RegionalRollbackVarianceStatus.QUEUED:
                return next_ == RegionalRollbackVarianceStatus.FAILED
            case RegionalRollbackVarianceStatus.RUNNING:
                match next_:
                    case RegionalRollbackVarianceStatus.FAILED:
                        return True
                return False
            case RegionalRollbackVarianceStatus.DONE:
                match next_:
                    case RegionalRollbackVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalRollbackVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rollback variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional rollback variance'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.retries) * float(self.capacity), 2)

    def copy(self) -> RegionalRollbackVariance:
        return RegionalRollbackVariance(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            capacity=self.capacity,
            notes=self.notes,
            partition=self.partition,
            discount=self.discount,
            country=self.country,
            freshness_hours=self.freshness_hours,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_rollback_variance(code: str, label: str) -> RegionalRollbackVariance:
    """Starts a regional rollback variance in status new."""
    return RegionalRollbackVariance(
        code=code,
        label=label,
        floor_value=0.0,
        capacity=0,
        notes="",
        partition="",
        discount=0.0,
        country="",
        freshness_hours=0,
        retries=0,
        status=RegionalRollbackVarianceStatus.NEW,
    )


class RegionalRollbackVarianceRule(Protocol):
    """A rule a regional rollback variance must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRollbackVariance) -> list[str]: ...


@dataclass
class RegionalRollbackVarianceRequiredLabelRule:
    message: str

    def check(self, item: RegionalRollbackVariance) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRollbackVarianceLabelLengthRule:
    max_length: int

    def check(self, item: RegionalRollbackVariance) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRollbackVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalRollbackVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class RegionalRollbackVarianceValidator:
    """Runs every rule of a regional rollback variance."""

    rules: list[RegionalRollbackVarianceRule]

    def validate(self, item: RegionalRollbackVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalRollbackVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRollbackVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rollback_variance_validator() -> RegionalRollbackVarianceValidator:
    return RegionalRollbackVarianceValidator(
        rules=[RegionalRollbackVarianceRequiredLabelRule(message="regional rollback variance needs this field"), RegionalRollbackVarianceLabelLengthRule(max_length=1000), RegionalRollbackVarianceAllowedCodeRule(allowed=["rolling"])],
    )


class RegionalRollbackVarianceStore(Protocol):
    """Keeps regional rollback variances by code."""

    def find(self, code: str) -> RegionalRollbackVariance | None: ...

    def save(self, item: RegionalRollbackVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalRollbackVariance]: ...


@dataclass
class MemoryRegionalRollbackVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalRollbackVariance]
    order: list[str]

    def find(self, code: str) -> RegionalRollbackVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalRollbackVariance) -> None:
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

    def list(self) -> list[RegionalRollbackVariance]:
        out: list[RegionalRollbackVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_rollback_variance_store() -> RegionalRollbackVarianceStore:
    return MemoryRegionalRollbackVarianceStore(items={}, order=[])


@dataclass
class CachedRegionalRollbackVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalRollbackVarianceStore
    entries: dict[str, RegionalRollbackVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalRollbackVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalRollbackVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalRollbackVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalRollbackVariance]:
        return self.inner.list()


def new_cached_regional_rollback_variance_store(
    inner: MemoryRegionalRollbackVarianceStore,
    ttl: int,
    clock: Clock,
) -> RegionalRollbackVarianceStore:
    return CachedRegionalRollbackVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalRollbackVarianceQuery:
    """Selects regional rollback variances. Empty fields match all."""

    country: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalRollbackVariance) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalRollbackVariance]) -> list[RegionalRollbackVariance]:
        matched: list[RegionalRollbackVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_rollback_variances(
    store: RegionalRollbackVarianceStore,
    query: RegionalRollbackVarianceQuery,
) -> list[RegionalRollbackVariance]:
    return query.apply(store.list())


@dataclass
class RegionalRollbackVarianceView:
    """How screens and exports show a regional rollback variance."""

    code: str
    label: str
    floor_value: str
    capacity: str
    notes_text: str
    partition: str
    discount: str
    country: str
    freshness_hours: str
    retries: str
    status_label: str


def to_regional_rollback_variance_view(item: RegionalRollbackVariance) -> RegionalRollbackVarianceView:
    return RegionalRollbackVarianceView(
        code=item.code,
        label=item.label,
        floor_value=format(item.floor_value, ".2f"),
        capacity=str(item.capacity),
        notes_text=item.notes,
        partition=item.partition,
        discount=format(item.discount, ".2f"),
        country=truncate(item.country, 120),
        freshness_hours=str(item.freshness_hours),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_regional_rollback_variance_views(
    items: list[RegionalRollbackVariance],
) -> list[RegionalRollbackVarianceView]:
    views: list[RegionalRollbackVarianceView] = []
    for item in items:
        views.append(to_regional_rollback_variance_view(item))
    return views


def sum_regional_rollback_variance_view(view: RegionalRollbackVarianceView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_capacity = int(view.capacity)
    parsed_discount = float(view.discount)
    return parsed_floor_value + float(parsed_capacity) + parsed_discount


def probe_regional_rollback_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-rollback-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_rollback_variance_code(code: str) -> str:
    """Puts a regional rollback variance code in its canonical RRV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RRV-"):
        return clean
    return f"RRV-{clean.replace(' ', '-')}"


def regional_rollback_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53307.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53307.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_regional_rollback_variance(score: float) -> str:
    """Names the band a regional rollback variance score falls in."""
    if score < 25.7:
        return "low"
    if score < 82.5:
        return "elevated"
    return "minimal"
