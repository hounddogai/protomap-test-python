"""Primary tag policy milestones: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryTagPolicyMilestoneStatus(StrEnum):
    """Where a primary tag policy milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryTagPolicyMilestone:
    """A primary tag policy milestone as the tag policy team keeps it."""

    code: str
    label: str
    priority: int
    maximum: float
    row_count: int
    ends_at: int
    cost: float
    external_ref: str
    status: PrimaryTagPolicyMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTagPolicyMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryTagPolicyMilestoneStatus) -> bool:
        match self.status:
            case PrimaryTagPolicyMilestoneStatus.PROPOSED:
                match next_:
                    case PrimaryTagPolicyMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryTagPolicyMilestoneStatus.APPROVED:
                return next_ == PrimaryTagPolicyMilestoneStatus.REJECTED
            case PrimaryTagPolicyMilestoneStatus.REJECTED:
                match next_:
                    case PrimaryTagPolicyMilestoneStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryTagPolicyMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary tag policy milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary tag policy milestone'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.ends_at) + self.cost, 2)

    def copy(self) -> PrimaryTagPolicyMilestone:
        return PrimaryTagPolicyMilestone(
            code=self.code,
            label=self.label,
            priority=self.priority,
            maximum=self.maximum,
            row_count=self.row_count,
            ends_at=self.ends_at,
            cost=self.cost,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_tag_policy_milestone(code: str, label: str) -> PrimaryTagPolicyMilestone:
    """Starts a primary tag policy milestone in status proposed."""
    return PrimaryTagPolicyMilestone(
        code=code,
        label=label,
        priority=0,
        maximum=0.0,
        row_count=0,
        ends_at=0,
        cost=0.0,
        external_ref="",
        status=PrimaryTagPolicyMilestoneStatus.PROPOSED,
    )


class PrimaryTagPolicyMilestoneRule(Protocol):
    """A rule a primary tag policy milestone must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryTagPolicyMilestone) -> list[str]: ...


@dataclass
class PrimaryTagPolicyMilestoneAllowedLabelRule:
    allowed: list[str]

    def check(self, item: PrimaryTagPolicyMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class PrimaryTagPolicyMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryTagPolicyMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTagPolicyMilestoneRequiredCodeRule:
    message: str

    def check(self, item: PrimaryTagPolicyMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTagPolicyMilestoneValidator:
    """Runs every rule of a primary tag policy milestone."""

    rules: list[PrimaryTagPolicyMilestoneRule]

    def validate(self, item: PrimaryTagPolicyMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryTagPolicyMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryTagPolicyMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_tag_policy_milestone_validator() -> PrimaryTagPolicyMilestoneValidator:
    return PrimaryTagPolicyMilestoneValidator(
        rules=[PrimaryTagPolicyMilestoneAllowedLabelRule(allowed=["regional", "strict", "legacy"]), PrimaryTagPolicyMilestoneCodeLengthRule(max_length=1000), PrimaryTagPolicyMilestoneRequiredCodeRule(message="primary tag policy milestone needs a value")],
    )


class PrimaryTagPolicyMilestoneStore(Protocol):
    """Keeps primary tag policy milestones by code."""

    def find(self, code: str) -> PrimaryTagPolicyMilestone | None: ...

    def save(self, item: PrimaryTagPolicyMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryTagPolicyMilestone]: ...


@dataclass
class MemoryPrimaryTagPolicyMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryTagPolicyMilestone]
    order: list[str]

    def find(self, code: str) -> PrimaryTagPolicyMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryTagPolicyMilestone) -> None:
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

    def list(self) -> list[PrimaryTagPolicyMilestone]:
        out: list[PrimaryTagPolicyMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_tag_policy_milestone_store() -> PrimaryTagPolicyMilestoneStore:
    return MemoryPrimaryTagPolicyMilestoneStore(items={}, order=[])


@dataclass
class CachedPrimaryTagPolicyMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryTagPolicyMilestoneStore
    entries: dict[str, PrimaryTagPolicyMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryTagPolicyMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryTagPolicyMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryTagPolicyMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryTagPolicyMilestone]:
        return self.inner.list()


def new_cached_primary_tag_policy_milestone_store(
    inner: MemoryPrimaryTagPolicyMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PrimaryTagPolicyMilestoneStore:
    return CachedPrimaryTagPolicyMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryTagPolicyMilestoneQuery:
    """Selects primary tag policy milestones. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryTagPolicyMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryTagPolicyMilestone]) -> list[PrimaryTagPolicyMilestone]:
        matched: list[PrimaryTagPolicyMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_tag_policy_milestones(
    store: PrimaryTagPolicyMilestoneStore,
    query: PrimaryTagPolicyMilestoneQuery,
) -> list[PrimaryTagPolicyMilestone]:
    return query.apply(store.list())


@dataclass
class PrimaryTagPolicyMilestoneView:
    """How screens and exports show a primary tag policy milestone."""

    code: str
    label_text: str
    priority: str
    maximum: str
    row_count_text: str
    ends_at_text: str
    cost_text: str
    external_ref_text: str
    status_label: str


def to_primary_tag_policy_milestone_view(item: PrimaryTagPolicyMilestone) -> PrimaryTagPolicyMilestoneView:
    return PrimaryTagPolicyMilestoneView(
        code=truncate(item.code, 40),
        label_text=item.label,
        priority=str(item.priority),
        maximum=format(item.maximum, ".2f"),
        row_count_text=str(item.row_count),
        ends_at_text=str(item.ends_at),
        cost_text=format(item.cost, ".2f"),
        external_ref_text=truncate(item.external_ref, 64),
        status_label=f"{item.status}".upper(),
    )


def to_primary_tag_policy_milestone_views(
    items: list[PrimaryTagPolicyMilestone],
) -> list[PrimaryTagPolicyMilestoneView]:
    views: list[PrimaryTagPolicyMilestoneView] = []
    for item in items:
        views.append(to_primary_tag_policy_milestone_view(item))
    return views


def sum_primary_tag_policy_milestone_view(view: PrimaryTagPolicyMilestoneView) -> float:
    parsed_priority = int(view.priority)
    parsed_maximum = float(view.maximum)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_priority) + parsed_maximum + float(parsed_row_count)


@dataclass
class PrimaryTagPolicyMilestoneService:
    """Moves primary tag policy milestones through their life cycle and keeps a journal of what it did."""

    store: PrimaryTagPolicyMilestoneStore
    validator: PrimaryTagPolicyMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary tag policy milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryTagPolicyMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary tag policy milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryTagPolicyMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_tag_policy_milestone_service(
    store: PrimaryTagPolicyMilestoneStore,
    clock: Clock,
) -> PrimaryTagPolicyMilestoneService:
    return PrimaryTagPolicyMilestoneService(
        store=store,
        validator=default_primary_tag_policy_milestone_validator(),
        clock=clock,
        journal=[],
    )


def primary_tag_policy_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_tag_policy_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-tag-policy-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_tag_policy_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_primary_tag_policy_milestone(score: float) -> str:
    """Names the band a primary tag policy milestone score falls in."""
    if score < 25.5:
        return "ok"
    if score < 62.1:
        return "critical"
    if score < 69.7:
        return "low"
    if score < 94.5:
        return "medium"
    return "minimal"
