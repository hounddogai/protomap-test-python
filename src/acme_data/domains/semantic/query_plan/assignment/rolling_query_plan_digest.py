"""Rolling query plan digests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingQueryPlanDigestStatus(StrEnum):
    """Where a rolling query plan digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingQueryPlanDigest:
    """A rolling query plan digest. Its code is unique within a tenant."""

    code: str
    label: str
    ceiling: float
    notes: str
    minimum: float
    checksum: str
    status: RollingQueryPlanDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingQueryPlanDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingQueryPlanDigestStatus) -> bool:
        match self.status:
            case RollingQueryPlanDigestStatus.DRAFT:
                return next_ == RollingQueryPlanDigestStatus.SUSPENDED or next_ == RollingQueryPlanDigestStatus.CLOSED
            case RollingQueryPlanDigestStatus.PENDING:
                match next_:
                    case RollingQueryPlanDigestStatus.ACTIVE:
                        return True
                return False
            case RollingQueryPlanDigestStatus.ACTIVE:
                match next_:
                    case RollingQueryPlanDigestStatus.CLOSED:
                        return True
                return False
            case RollingQueryPlanDigestStatus.SUSPENDED:
                return next_ == RollingQueryPlanDigestStatus.CLOSED
        return False

    def move_to(self, next_: RollingQueryPlanDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling query plan digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_exposure(self) -> float:
        return round(self.ceiling - self.minimum, 2)

    def copy(self) -> RollingQueryPlanDigest:
        return RollingQueryPlanDigest(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            notes=self.notes,
            minimum=self.minimum,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_query_plan_digest(code: str, label: str) -> RollingQueryPlanDigest:
    """Starts a rolling query plan digest in status draft."""
    return RollingQueryPlanDigest(
        code=code,
        label=label,
        ceiling=0.0,
        notes="",
        minimum=0.0,
        checksum="",
        status=RollingQueryPlanDigestStatus.DRAFT,
    )


class RollingQueryPlanDigestRule(Protocol):
    """A rule a rolling query plan digest must pass. Check returns its problems, or none."""

    def check(self, item: RollingQueryPlanDigest) -> list[str]: ...


@dataclass
class RollingQueryPlanDigestRequiredLabelRule:
    message: str

    def check(self, item: RollingQueryPlanDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQueryPlanDigestRequiredCodeRule:
    message: str

    def check(self, item: RollingQueryPlanDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingQueryPlanDigestAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: RollingQueryPlanDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is below minimum"]
        return []


@dataclass
class RollingQueryPlanDigestNotesLengthRule:
    max_length: int

    def check(self, item: RollingQueryPlanDigest) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingQueryPlanDigestValidator:
    """Runs every rule of a rolling query plan digest."""

    rules: list[RollingQueryPlanDigestRule]

    def validate(self, item: RollingQueryPlanDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingQueryPlanDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingQueryPlanDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_query_plan_digest_validator() -> RollingQueryPlanDigestValidator:
    return RollingQueryPlanDigestValidator(
        rules=[RollingQueryPlanDigestRequiredLabelRule(message="rolling query plan digest needs an entry"), RollingQueryPlanDigestRequiredCodeRule(message="rolling query plan digest needs a value"), RollingQueryPlanDigestAllowedChecksumRule(allowed=["lenient", "fallback"]), RollingQueryPlanDigestNotesLengthRule(max_length=3600)],
    )


class RollingQueryPlanDigestStore(Protocol):
    """Keeps rolling query plan digests by code."""

    def find(self, code: str) -> RollingQueryPlanDigest | None: ...

    def save(self, item: RollingQueryPlanDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingQueryPlanDigest]: ...


@dataclass
class MemoryRollingQueryPlanDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingQueryPlanDigest]
    order: list[str]

    def find(self, code: str) -> RollingQueryPlanDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingQueryPlanDigest) -> None:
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

    def list(self) -> list[RollingQueryPlanDigest]:
        out: list[RollingQueryPlanDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_query_plan_digest_store() -> RollingQueryPlanDigestStore:
    return MemoryRollingQueryPlanDigestStore(items={}, order=[])


@dataclass
class CachedRollingQueryPlanDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingQueryPlanDigestStore
    entries: dict[str, RollingQueryPlanDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingQueryPlanDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingQueryPlanDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingQueryPlanDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingQueryPlanDigest]:
        return self.inner.list()


def new_cached_rolling_query_plan_digest_store(
    inner: MemoryRollingQueryPlanDigestStore,
    ttl: int,
    clock: Clock,
) -> RollingQueryPlanDigestStore:
    return CachedRollingQueryPlanDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingQueryPlanDigestQuery:
    """Selects rolling query plan digests. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingQueryPlanDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingQueryPlanDigest]) -> list[RollingQueryPlanDigest]:
        matched: list[RollingQueryPlanDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_query_plan_digests(
    store: RollingQueryPlanDigestStore,
    query: RollingQueryPlanDigestQuery,
) -> list[RollingQueryPlanDigest]:
    return query.apply(store.list())


@dataclass
class RollingQueryPlanDigestView:
    """How screens and exports show a rolling query plan digest."""

    code: str
    label: str
    ceiling: str
    notes: str
    minimum: str
    checksum_text: str
    status_label: str


def to_rolling_query_plan_digest_view(item: RollingQueryPlanDigest) -> RollingQueryPlanDigestView:
    return RollingQueryPlanDigestView(
        code=item.code,
        label=truncate(item.label, 120),
        ceiling=format(item.ceiling, ".2f"),
        notes=item.notes,
        minimum=format(item.minimum, ".2f"),
        checksum_text=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_query_plan_digest_views(items: list[RollingQueryPlanDigest]) -> list[RollingQueryPlanDigestView]:
    views: list[RollingQueryPlanDigestView] = []
    for item in items:
        views.append(to_rolling_query_plan_digest_view(item))
    return views


def sum_rolling_query_plan_digest_view(view: RollingQueryPlanDigestView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_minimum = float(view.minimum)
    return parsed_ceiling + parsed_minimum


@dataclass
class RollingQueryPlanDigestWorkflow:
    """Moves rolling query plan digests through their life cycle and keeps a journal of what it did."""

    store: RollingQueryPlanDigestStore
    validator: RollingQueryPlanDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query plan digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingQueryPlanDigestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query plan digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingQueryPlanDigestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_rolling_query_plan_digest_workflow(
    store: RollingQueryPlanDigestStore,
    clock: Clock,
) -> RollingQueryPlanDigestWorkflow:
    return RollingQueryPlanDigestWorkflow(
        store=store,
        validator=default_rolling_query_plan_digest_validator(),
        clock=clock,
        journal=[],
    )


def rolling_query_plan_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_query_plan_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97600.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97600.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rolling_query_plan_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-query-plan-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rolling_query_plan_digest(score: float) -> str:
    """Names the band a rolling query plan digest score falls in."""
    if score < 13.5:
        return "critical"
    if score < 20.7:
        return "elevated"
    if score < 22.6:
        return "high"
    if score < 73.0:
        return "low"
    return "watch"
