"""Tag policy milestones: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.notice.certification_milestone import (
    classify_certification_milestone,
)
from acme_data.domains.catalogops.certification.notice.certification_record import CertificationRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class TagPolicyMilestoneStatus(StrEnum):
    """Where a tag policy milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TagPolicyMilestone:
    """A tag policy milestone as the tag policy team keeps it."""

    code: str
    title: str
    created_at: int
    pinned: bool
    cost: float
    starts_at: int
    status: TagPolicyMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyMilestoneStatus) -> bool:
        match self.status:
            case TagPolicyMilestoneStatus.NEW:
                return next_ == TagPolicyMilestoneStatus.FAILED
            case TagPolicyMilestoneStatus.QUEUED:
                match next_:
                    case TagPolicyMilestoneStatus.DONE | TagPolicyMilestoneStatus.FAILED:
                        return True
                return False
            case TagPolicyMilestoneStatus.RUNNING:
                match next_:
                    case TagPolicyMilestoneStatus.DONE | TagPolicyMilestoneStatus.FAILED:
                        return True
                return False
            case TagPolicyMilestoneStatus.DONE:
                match next_:
                    case TagPolicyMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'tag policy milestone'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.starts_at) - self.cost, 2)

    def copy(self) -> TagPolicyMilestone:
        return TagPolicyMilestone(
            code=self.code,
            title=self.title,
            created_at=self.created_at,
            pinned=self.pinned,
            cost=self.cost,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_milestone(code: str, title: str) -> TagPolicyMilestone:
    """Starts a tag policy milestone in status new."""
    return TagPolicyMilestone(
        code=code,
        title=title,
        created_at=0,
        pinned=False,
        cost=0.0,
        starts_at=0,
        status=TagPolicyMilestoneStatus.NEW,
    )


class TagPolicyMilestoneRule(Protocol):
    """A rule a tag policy milestone must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyMilestone) -> list[str]: ...


@dataclass
class TagPolicyMilestoneStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyMilestone) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyMilestonePinnedGuardRule:
    limit: int

    def check(self, item: TagPolicyMilestone) -> list[str]:
        if item.pinned and item.created_at > self.limit:
            return [f"created at {item.created_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class TagPolicyMilestoneRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyMilestoneValidator:
    """Runs every rule of a tag policy milestone."""

    rules: list[TagPolicyMilestoneRule]

    def validate(self, item: TagPolicyMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_milestone_validator() -> TagPolicyMilestoneValidator:
    return TagPolicyMilestoneValidator(
        rules=[TagPolicyMilestoneStartsAtRangeRule(min=3600, max=86400), TagPolicyMilestonePinnedGuardRule(limit=16), TagPolicyMilestoneRequiredCodeRule(message="tag policy milestone needs this field")],
    )


class TagPolicyMilestoneStore(Protocol):
    """Keeps tag policy milestones by code."""

    def find(self, code: str) -> TagPolicyMilestone | None: ...

    def save(self, item: TagPolicyMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyMilestone]: ...


@dataclass
class MemoryTagPolicyMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyMilestone]
    order: list[str]

    def find(self, code: str) -> TagPolicyMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyMilestone) -> None:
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

    def list(self) -> list[TagPolicyMilestone]:
        out: list[TagPolicyMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_milestone_store() -> TagPolicyMilestoneStore:
    return MemoryTagPolicyMilestoneStore(items={}, order=[])


@dataclass
class CachedTagPolicyMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyMilestoneStore
    entries: dict[str, TagPolicyMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyMilestone]:
        return self.inner.list()


def new_cached_tag_policy_milestone_store(
    inner: MemoryTagPolicyMilestoneStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyMilestoneStore:
    return CachedTagPolicyMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TagPolicyMilestoneQuery:
    """Selects tag policy milestones. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyMilestone]) -> list[TagPolicyMilestone]:
        matched: list[TagPolicyMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_milestones(
    store: TagPolicyMilestoneStore,
    query: TagPolicyMilestoneQuery,
) -> list[TagPolicyMilestone]:
    return query.apply(store.list())


class TagPolicyMilestoneStep(Protocol):
    """One step of the tag policy milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyMilestone, value: float) -> float: ...


@dataclass
class TagPolicyMilestoneCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: TagPolicyMilestone, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class FlaggedTagPolicyMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleTagPolicyMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TagPolicyMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TagPolicyMilestoneEngine:
    """Runs the tag policy milestone steps in order and keeps a trace of each."""

    steps: list[TagPolicyMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TagPolicyMilestone) -> float:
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

    def evaluate_all(self, items: list[TagPolicyMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tag_policy_milestone_engine(flags: Registry) -> TagPolicyMilestoneEngine:
    return TagPolicyMilestoneEngine(
        steps=[TagPolicyMilestoneCostOffsetAdjuster(weight=1.75), FlaggedTagPolicyMilestoneAdjuster(flags=flags, flag="tag-policy-milestone-weighted", percent=1.9), TitleTagPolicyMilestoneAdjuster(factors={"central": 0.91, "south": 0.91})],
        trace=[],
        floor=0.5,
        ceiling=21605.0,
    )


@dataclass
class TagPolicyMilestoneView:
    """How screens and exports show a tag policy milestone."""

    code: str
    title: str
    created_at: str
    pinned: str
    cost: str
    starts_at: str
    status_label: str


def to_tag_policy_milestone_view(item: TagPolicyMilestone) -> TagPolicyMilestoneView:
    return TagPolicyMilestoneView(
        code=item.code,
        title=item.title,
        created_at=str(item.created_at),
        pinned=f"{item.pinned}",
        cost=format(item.cost, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_milestone_views(items: list[TagPolicyMilestone]) -> list[TagPolicyMilestoneView]:
    views: list[TagPolicyMilestoneView] = []
    for item in items:
        views.append(to_tag_policy_milestone_view(item))
    return views


def sum_tag_policy_milestone_view(view: TagPolicyMilestoneView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_cost = float(view.cost)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_created_at) + parsed_cost + float(parsed_starts_at)


@dataclass
class TagPolicyMilestoneService:
    """Moves tag policy milestones through their life cycle and keeps a journal of what it did."""

    store: TagPolicyMilestoneStore
    validator: TagPolicyMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy milestone {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tag_policy_milestone_service(
    store: TagPolicyMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> TagPolicyMilestoneService:
    return TagPolicyMilestoneService(
        store=store,
        validator=default_tag_policy_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_milestone_engine(flags),
    )


def tag_policy_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_tag_policy_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tag_policy_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_certification_records_for_milestone(items: list[CertificationRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_tag_policy_milestones_from_record(items: list[CertificationRecord]) -> list[TagPolicyMilestone]:
    out: list[TagPolicyMilestone] = []
    for item in items:
        derived = new_tag_policy_milestone(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_tag_policy_milestone(item: TagPolicyMilestone) -> str:
    return classify_certification_milestone(item.weighted_value())
