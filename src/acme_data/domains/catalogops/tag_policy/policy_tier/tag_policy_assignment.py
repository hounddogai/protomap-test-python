"""Tag policy assignments: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.policy_item.adaptive_tag_policy_metric import AdaptiveTagPolicyMetric
from acme_data.domains.catalogops.tag_policy.policy_item.capped_tag_policy_draft import (
    capped_tag_policy_draft_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class TagPolicyAssignmentStatus(StrEnum):
    """Where a tag policy assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TagPolicyAssignment:
    """A tag policy assignment. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    reviewer: str
    category: str
    summary: str
    margin: float
    schema_version: int
    sample_rate: float
    owner_team: str
    feature_name: str
    status: TagPolicyAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyAssignmentStatus) -> bool:
        match self.status:
            case TagPolicyAssignmentStatus.DRAFT:
                match next_:
                    case TagPolicyAssignmentStatus.ACTIVE:
                        return True
                return False
            case TagPolicyAssignmentStatus.PENDING:
                return next_ == TagPolicyAssignmentStatus.CLOSED
            case TagPolicyAssignmentStatus.ACTIVE:
                return next_ == TagPolicyAssignmentStatus.SUSPENDED or next_ == TagPolicyAssignmentStatus.CLOSED
            case TagPolicyAssignmentStatus.SUSPENDED:
                return next_ == TagPolicyAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: TagPolicyAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(self.sample_rate - float(self.schema_version), 2)

    def copy(self) -> TagPolicyAssignment:
        return TagPolicyAssignment(
            code=self.code,
            name=self.name,
            archived=self.archived,
            reviewer=self.reviewer,
            category=self.category,
            summary=self.summary,
            margin=self.margin,
            schema_version=self.schema_version,
            sample_rate=self.sample_rate,
            owner_team=self.owner_team,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tag_policy_assignment(code: str, name: str) -> TagPolicyAssignment:
    """Starts a tag policy assignment in status draft."""
    return TagPolicyAssignment(
        code=code,
        name=name,
        archived=False,
        reviewer="",
        category="",
        summary="",
        margin=0.0,
        schema_version=0,
        sample_rate=0.0,
        owner_team="",
        feature_name="",
        status=TagPolicyAssignmentStatus.DRAFT,
    )


class TagPolicyAssignmentRule(Protocol):
    """A rule a tag policy assignment must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyAssignment) -> list[str]: ...


@dataclass
class TagPolicyAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyAssignmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyAssignment) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyAssignmentNameLengthRule:
    max_length: int

    def check(self, item: TagPolicyAssignment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyAssignmentMarginRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyAssignment) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyAssignmentCategoryLengthRule:
    max_length: int

    def check(self, item: TagPolicyAssignment) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyAssignmentValidator:
    """Runs every rule of a tag policy assignment."""

    rules: list[TagPolicyAssignmentRule]

    def validate(self, item: TagPolicyAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_assignment_validator() -> TagPolicyAssignmentValidator:
    return TagPolicyAssignmentValidator(
        rules=[TagPolicyAssignmentCodePrefixRule(prefix="REF"), TagPolicyAssignmentCodeLengthRule(max_length=3600), TagPolicyAssignmentSampleRateRangeRule(min=7.9, max=3360.2), TagPolicyAssignmentNameLengthRule(max_length=80), TagPolicyAssignmentMarginRangeRule(min=6.6, max=318.8), TagPolicyAssignmentCategoryLengthRule(max_length=255)],
    )


class TagPolicyAssignmentStore(Protocol):
    """Keeps tag policy assignments by code."""

    def find(self, code: str) -> TagPolicyAssignment | None: ...

    def save(self, item: TagPolicyAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyAssignment]: ...


@dataclass
class MemoryTagPolicyAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyAssignment]
    order: list[str]

    def find(self, code: str) -> TagPolicyAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyAssignment) -> None:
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

    def list(self) -> list[TagPolicyAssignment]:
        out: list[TagPolicyAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_assignment_store() -> TagPolicyAssignmentStore:
    return MemoryTagPolicyAssignmentStore(items={}, order=[])


@dataclass
class CachedTagPolicyAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyAssignmentStore
    entries: dict[str, TagPolicyAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyAssignment]:
        return self.inner.list()


def new_cached_tag_policy_assignment_store(
    inner: MemoryTagPolicyAssignmentStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyAssignmentStore:
    return CachedTagPolicyAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TagPolicyAssignmentQuery:
    """Selects tag policy assignments. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyAssignment]) -> list[TagPolicyAssignment]:
        matched: list[TagPolicyAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_assignments(
    store: TagPolicyAssignmentStore,
    query: TagPolicyAssignmentQuery,
) -> list[TagPolicyAssignment]:
    return query.apply(store.list())


@dataclass
class TagPolicyAssignmentView:
    """How screens and exports show a tag policy assignment."""

    code: str
    name_text: str
    archived: str
    reviewer_text: str
    category: str
    summary: str
    margin: str
    schema_version_text: str
    sample_rate: str
    owner_team: str
    feature_name: str
    status_label: str


def to_tag_policy_assignment_view(item: TagPolicyAssignment) -> TagPolicyAssignmentView:
    return TagPolicyAssignmentView(
        code=item.code,
        name_text=item.name,
        archived=f"{item.archived}",
        reviewer_text=item.reviewer,
        category=item.category,
        summary=item.summary,
        margin=format(item.margin, ".2f"),
        schema_version_text=str(item.schema_version),
        sample_rate=format(item.sample_rate, ".2f"),
        owner_team=truncate(item.owner_team, 64),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_assignment_views(items: list[TagPolicyAssignment]) -> list[TagPolicyAssignmentView]:
    views: list[TagPolicyAssignmentView] = []
    for item in items:
        views.append(to_tag_policy_assignment_view(item))
    return views


def sum_tag_policy_assignment_view(view: TagPolicyAssignmentView) -> float:
    parsed_margin = float(view.margin)
    parsed_schema_version = int(view.schema_version_text)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_margin + float(parsed_schema_version) + parsed_sample_rate


@dataclass
class TagPolicyAssignmentManager:
    """Moves tag policy assignments through their life cycle and keeps a journal of what it did."""

    store: TagPolicyAssignmentStore
    validator: TagPolicyAssignmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyAssignmentStatus.CLOSED)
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


def new_tag_policy_assignment_manager(store: TagPolicyAssignmentStore, clock: Clock) -> TagPolicyAssignmentManager:
    return TagPolicyAssignmentManager(
        store=store,
        validator=default_tag_policy_assignment_validator(),
        clock=clock,
        journal=[],
    )


def tag_policy_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tag_policy_assignment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_adaptive_tag_policy_metrics_for_assignment(items: list[AdaptiveTagPolicyMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_tag_policy_assignments_from_metric(items: list[AdaptiveTagPolicyMetric]) -> list[TagPolicyAssignment]:
    out: list[TagPolicyAssignment] = []
    for item in items:
        derived = new_tag_policy_assignment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_tag_policy_assignment(item: TagPolicyAssignment) -> float:
    return capped_tag_policy_draft_weight(3, True)
