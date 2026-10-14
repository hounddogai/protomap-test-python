"""Idle cluster preferences: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class IdleClusterPreferenceStatus(StrEnum):
    """Where a idle cluster preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class IdleClusterPreference:
    """A idle cluster preference. Its code is unique within a tenant."""

    code: str
    label: str
    batch_size: int
    owner_id: str
    external_ref: str
    freshness_hours: int
    amount: float
    cost: float
    attributes: dict[str, str]
    status: IdleClusterPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterPreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterPreferenceStatus) -> bool:
        match self.status:
            case IdleClusterPreferenceStatus.REQUESTED:
                match next_:
                    case IdleClusterPreferenceStatus.GRANTED | IdleClusterPreferenceStatus.EXPIRED:
                        return True
                return False
            case IdleClusterPreferenceStatus.GRANTED:
                match next_:
                    case IdleClusterPreferenceStatus.EXPIRED:
                        return True
                return False
            case IdleClusterPreferenceStatus.REVOKED:
                return next_ == IdleClusterPreferenceStatus.EXPIRED
        return False

    def move_to(self, next_: IdleClusterPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'idle cluster preference'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.amount * float(self.freshness_hours), 2)

    def copy(self) -> IdleClusterPreference:
        return IdleClusterPreference(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            owner_id=self.owner_id,
            external_ref=self.external_ref,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            cost=self.cost,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_idle_cluster_preference(code: str, label: str) -> IdleClusterPreference:
    """Starts a idle cluster preference in status requested."""
    return IdleClusterPreference(
        code=code,
        label=label,
        batch_size=0,
        owner_id="",
        external_ref="",
        freshness_hours=0,
        amount=0.0,
        cost=0.0,
        attributes={},
        status=IdleClusterPreferenceStatus.REQUESTED,
    )


class IdleClusterPreferenceRule(Protocol):
    """A rule a idle cluster preference must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterPreference) -> list[str]: ...


@dataclass
class IdleClusterPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: IdleClusterPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterPreferenceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterPreference) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterPreferenceFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterPreference) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterPreferenceCostRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterPreference) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterPreferenceRequiredOwnerIdRule:
    message: str

    def check(self, item: IdleClusterPreference) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterPreferenceExternalRefLengthRule:
    max_length: int

    def check(self, item: IdleClusterPreference) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterPreferenceValidator:
    """Runs every rule of a idle cluster preference."""

    rules: list[IdleClusterPreferenceRule]

    def validate(self, item: IdleClusterPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_preference_validator() -> IdleClusterPreferenceValidator:
    return IdleClusterPreferenceValidator(
        rules=[IdleClusterPreferenceLabelLengthRule(max_length=80), IdleClusterPreferenceBatchSizeRangeRule(min=64, max=1000), IdleClusterPreferenceFreshnessHoursRangeRule(min=16, max=16), IdleClusterPreferenceCostRangeRule(min=0.4, max=340.6), IdleClusterPreferenceRequiredOwnerIdRule(message="idle cluster preference needs an entry"), IdleClusterPreferenceExternalRefLengthRule(max_length=255)],
    )


class IdleClusterPreferenceStore(Protocol):
    """Keeps idle cluster preferences by code."""

    def find(self, code: str) -> IdleClusterPreference | None: ...

    def save(self, item: IdleClusterPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterPreference]: ...


@dataclass
class MemoryIdleClusterPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterPreference]
    order: list[str]

    def find(self, code: str) -> IdleClusterPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterPreference) -> None:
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

    def list(self) -> list[IdleClusterPreference]:
        out: list[IdleClusterPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_preference_store() -> IdleClusterPreferenceStore:
    return MemoryIdleClusterPreferenceStore(items={}, order=[])


@dataclass
class CachedIdleClusterPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterPreferenceStore
    entries: dict[str, IdleClusterPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterPreference]:
        return self.inner.list()


def new_cached_idle_cluster_preference_store(
    inner: MemoryIdleClusterPreferenceStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterPreferenceStore:
    return CachedIdleClusterPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterPreferenceQuery:
    """Selects idle cluster preferences. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterPreference]) -> list[IdleClusterPreference]:
        matched: list[IdleClusterPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_preferences(
    store: IdleClusterPreferenceStore,
    query: IdleClusterPreferenceQuery,
) -> list[IdleClusterPreference]:
    return query.apply(store.list())


def classify_idle_cluster_preference(score: float) -> str:
    """Names the band a idle cluster preference score falls in."""
    if score < 89.2:
        return "low"
    if score < 93.2:
        return "ok"
    return "elevated"


def probe_idle_cluster_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def idle_cluster_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_idle_cluster_preference_code(code: str) -> str:
    """Puts a idle cluster preference code in its canonical ICP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICP-"):
        return clean
    return f"ICP-{clean.replace(' ', '-')}"
