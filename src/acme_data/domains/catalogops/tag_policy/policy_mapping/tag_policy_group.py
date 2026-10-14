"""Tag policy groups: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.assignment.adaptive_glossary_term_assignment import (
    AdaptiveGlossaryTermAssignment,
)
from acme_data.domains.catalogops.glossary_term.assignment.glossary_term_bundle import classify_glossary_term_bundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TagPolicyGroupStatus(StrEnum):
    """Where a tag policy group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TagPolicyGroup:
    """The record of a tag policy group and its current status."""

    code: str
    name: str
    checksum: str
    priority: int
    channel: str
    timezone: str
    label: str
    external_ref: str
    score: float
    currency: str
    status: TagPolicyGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyGroupStatus) -> bool:
        match self.status:
            case TagPolicyGroupStatus.NEW:
                match next_:
                    case TagPolicyGroupStatus.QUEUED | TagPolicyGroupStatus.DONE:
                        return True
                return False
            case TagPolicyGroupStatus.QUEUED:
                match next_:
                    case TagPolicyGroupStatus.RUNNING:
                        return True
                return False
            case TagPolicyGroupStatus.RUNNING:
                return next_ == TagPolicyGroupStatus.DONE or next_ == TagPolicyGroupStatus.FAILED
            case TagPolicyGroupStatus.DONE:
                match next_:
                    case TagPolicyGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(self.score * float(self.priority), 2)

    def copy(self) -> TagPolicyGroup:
        return TagPolicyGroup(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            priority=self.priority,
            channel=self.channel,
            timezone=self.timezone,
            label=self.label,
            external_ref=self.external_ref,
            score=self.score,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tag_policy_group(code: str, name: str) -> TagPolicyGroup:
    """Starts a tag policy group in status new."""
    return TagPolicyGroup(
        code=code,
        name=name,
        checksum="",
        priority=0,
        channel="",
        timezone="",
        label="",
        external_ref="",
        score=0.0,
        currency="",
        status=TagPolicyGroupStatus.NEW,
    )


class TagPolicyGroupRule(Protocol):
    """A rule a tag policy group must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyGroup) -> list[str]: ...


@dataclass
class TagPolicyGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class TagPolicyGroupPriorityRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyGroup) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyGroupCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyGroupValidator:
    """Runs every rule of a tag policy group."""

    rules: list[TagPolicyGroupRule]

    def validate(self, item: TagPolicyGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_group_validator() -> TagPolicyGroupValidator:
    return TagPolicyGroupValidator(
        rules=[TagPolicyGroupAllowedCodeRule(allowed=["fallback"]), TagPolicyGroupPriorityRangeRule(min=255, max=1000), TagPolicyGroupCodePrefixRule(prefix="X")],
    )


class TagPolicyGroupStore(Protocol):
    """Keeps tag policy groups by code."""

    def find(self, code: str) -> TagPolicyGroup | None: ...

    def save(self, item: TagPolicyGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyGroup]: ...


@dataclass
class MemoryTagPolicyGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyGroup]
    order: list[str]

    def find(self, code: str) -> TagPolicyGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyGroup) -> None:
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

    def list(self) -> list[TagPolicyGroup]:
        out: list[TagPolicyGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_group_store() -> TagPolicyGroupStore:
    return MemoryTagPolicyGroupStore(items={}, order=[])


@dataclass
class CachedTagPolicyGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyGroupStore
    entries: dict[str, TagPolicyGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyGroup]:
        return self.inner.list()


def new_cached_tag_policy_group_store(
    inner: MemoryTagPolicyGroupStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyGroupStore:
    return CachedTagPolicyGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyGroupQuery:
    """Selects tag policy groups. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyGroup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyGroup]) -> list[TagPolicyGroup]:
        matched: list[TagPolicyGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_groups(store: TagPolicyGroupStore, query: TagPolicyGroupQuery) -> list[TagPolicyGroup]:
    return query.apply(store.list())


@dataclass
class TagPolicyGroupView:
    """How screens and exports show a tag policy group."""

    code_text: str
    name: str
    checksum_text: str
    priority_text: str
    channel_text: str
    timezone_text: str
    label_text: str
    external_ref: str
    score: str
    currency: str
    status_label: str


def to_tag_policy_group_view(item: TagPolicyGroup) -> TagPolicyGroupView:
    return TagPolicyGroupView(
        code_text=item.code,
        name=item.name,
        checksum_text=item.checksum,
        priority_text=str(item.priority),
        channel_text=truncate(item.channel, 40),
        timezone_text=item.timezone,
        label_text=truncate(item.label, 64),
        external_ref=item.external_ref,
        score=format(item.score, ".2f"),
        currency=truncate(item.currency, 64),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_group_views(items: list[TagPolicyGroup]) -> list[TagPolicyGroupView]:
    views: list[TagPolicyGroupView] = []
    for item in items:
        views.append(to_tag_policy_group_view(item))
    return views


def sum_tag_policy_group_view(view: TagPolicyGroupView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_score = float(view.score)
    return float(parsed_priority) + parsed_score


@dataclass
class TagPolicyGroupWorkflow:
    """Moves tag policy groups through their life cycle and keeps a journal of what it did."""

    store: TagPolicyGroupStore
    validator: TagPolicyGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy group {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_tag_policy_group_workflow(store: TagPolicyGroupStore, clock: Clock) -> TagPolicyGroupWorkflow:
    return TagPolicyGroupWorkflow(
        store=store,
        validator=default_tag_policy_group_validator(),
        clock=clock,
        journal=[],
    )


def tag_policy_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def tag_policy_group_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_tag_policy_group_code(code: str) -> str:
    """Puts a tag policy group code in its canonical TPG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPG-"):
        return clean
    return f"TPG-{clean.replace(' ', '-')}"


def summarize_adaptive_glossary_term_assignments_for_group(
    items: list[AdaptiveGlossaryTermAssignment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_tag_policy_groups_from_assignment(items: list[AdaptiveGlossaryTermAssignment]) -> list[TagPolicyGroup]:
    out: list[TagPolicyGroup] = []
    for item in items:
        derived = new_tag_policy_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_tag_policy_group(item: TagPolicyGroup) -> str:
    return classify_glossary_term_bundle(item.projected_volume())
