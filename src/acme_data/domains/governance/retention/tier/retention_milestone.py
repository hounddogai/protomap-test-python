"""Retention milestones: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RetentionMilestoneStatus(StrEnum):
    """Where a retention milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RetentionMilestone:
    """A retention milestone. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    revision: int
    category: str
    country: str
    visible: bool
    cost: float
    locale: str
    status: RetentionMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RetentionMilestoneStatus) -> bool:
        match self.status:
            case RetentionMilestoneStatus.PROPOSED:
                match next_:
                    case RetentionMilestoneStatus.APPROVED | RetentionMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case RetentionMilestoneStatus.APPROVED:
                match next_:
                    case RetentionMilestoneStatus.REJECTED | RetentionMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case RetentionMilestoneStatus.REJECTED:
                match next_:
                    case RetentionMilestoneStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'retention milestone'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.bytes_scanned) - self.cost, 2)

    def copy(self) -> RetentionMilestone:
        return RetentionMilestone(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            category=self.category,
            country=self.country,
            visible=self.visible,
            cost=self.cost,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_retention_milestone(code: str, label: str) -> RetentionMilestone:
    """Starts a retention milestone in status proposed."""
    return RetentionMilestone(
        code=code,
        label=label,
        bytes_scanned=0,
        revision=0,
        category="",
        country="",
        visible=False,
        cost=0.0,
        locale="",
        status=RetentionMilestoneStatus.PROPOSED,
    )


class RetentionMilestoneRule(Protocol):
    """A rule a retention milestone must pass. Check returns its problems, or none."""

    def check(self, item: RetentionMilestone) -> list[str]: ...


@dataclass
class RetentionMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: RetentionMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionMilestoneVisibleGuardRule:
    limit: int

    def check(self, item: RetentionMilestone) -> list[str]:
        if item.visible and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while visible"]
        return []


@dataclass
class RetentionMilestoneCostRangeRule:
    min: float
    max: float

    def check(self, item: RetentionMilestone) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class RetentionMilestoneRequiredCodeRule:
    message: str

    def check(self, item: RetentionMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionMilestoneValidator:
    """Runs every rule of a retention milestone."""

    rules: list[RetentionMilestoneRule]

    def validate(self, item: RetentionMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_milestone_validator() -> RetentionMilestoneValidator:
    return RetentionMilestoneValidator(
        rules=[RetentionMilestoneCodePrefixRule(prefix="X"), RetentionMilestoneVisibleGuardRule(limit=32), RetentionMilestoneCostRangeRule(min=7.7, max=3992.6), RetentionMilestoneRequiredCodeRule(message="retention milestone needs an entry")],
    )


class RetentionMilestoneStore(Protocol):
    """Keeps retention milestones by code."""

    def find(self, code: str) -> RetentionMilestone | None: ...

    def save(self, item: RetentionMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionMilestone]: ...


@dataclass
class MemoryRetentionMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionMilestone]
    order: list[str]

    def find(self, code: str) -> RetentionMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionMilestone) -> None:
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

    def list(self) -> list[RetentionMilestone]:
        out: list[RetentionMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_milestone_store() -> RetentionMilestoneStore:
    return MemoryRetentionMilestoneStore(items={}, order=[])


@dataclass
class CachedRetentionMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionMilestoneStore
    entries: dict[str, RetentionMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionMilestone]:
        return self.inner.list()


def new_cached_retention_milestone_store(
    inner: MemoryRetentionMilestoneStore,
    ttl: int,
    clock: Clock,
) -> RetentionMilestoneStore:
    return CachedRetentionMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RetentionMilestoneQuery:
    """Selects retention milestones. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionMilestone) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionMilestone]) -> list[RetentionMilestone]:
        matched: list[RetentionMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_milestones(
    store: RetentionMilestoneStore,
    query: RetentionMilestoneQuery,
) -> list[RetentionMilestone]:
    return query.apply(store.list())


@dataclass
class RetentionMilestoneView:
    """How screens and exports show a retention milestone."""

    code: str
    label: str
    bytes_scanned_text: str
    revision: str
    category: str
    country: str
    visible: str
    cost: str
    locale_text: str
    status_label: str


def to_retention_milestone_view(item: RetentionMilestone) -> RetentionMilestoneView:
    return RetentionMilestoneView(
        code=item.code,
        label=truncate(item.label, 64),
        bytes_scanned_text=str(item.bytes_scanned),
        revision=str(item.revision),
        category=truncate(item.category, 120),
        country=truncate(item.country, 120),
        visible=f"{item.visible}",
        cost=format(item.cost, ".2f"),
        locale_text=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_retention_milestone_views(items: list[RetentionMilestone]) -> list[RetentionMilestoneView]:
    views: list[RetentionMilestoneView] = []
    for item in items:
        views.append(to_retention_milestone_view(item))
    return views


def sum_retention_milestone_view(view: RetentionMilestoneView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_revision = int(view.revision)
    parsed_cost = float(view.cost)
    return float(parsed_bytes_scanned) + float(parsed_revision) + parsed_cost


@dataclass
class RetentionMilestoneDesk:
    """Moves retention milestones through their life cycle and keeps a journal of what it did."""

    store: RetentionMilestoneStore
    validator: RetentionMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_retention_milestone_desk(store: RetentionMilestoneStore, clock: Clock) -> RetentionMilestoneDesk:
    return RetentionMilestoneDesk(
        store=store,
        validator=default_retention_milestone_validator(),
        clock=clock,
        journal=[],
    )


def classify_retention_milestone(score: float) -> str:
    """Names the band a retention milestone score falls in."""
    if score < 39.8:
        return "high"
    if score < 54.7:
        return "watch"
    if score < 78.3:
        return "elevated"
    return "critical"


def probe_retention_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def retention_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.69
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def retention_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
