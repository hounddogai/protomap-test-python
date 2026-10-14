"""Global feature view proposals: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class GlobalFeatureViewProposalStatus(StrEnum):
    """Where a global feature view proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalFeatureViewProposal:
    """The record of a global feature view proposal and its current status."""

    code: str
    name: str
    segment: str
    attempts: int
    unit: str
    reviewer: str
    region: str
    status: GlobalFeatureViewProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalFeatureViewProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalFeatureViewProposalStatus) -> bool:
        match self.status:
            case GlobalFeatureViewProposalStatus.NEW:
                match next_:
                    case GlobalFeatureViewProposalStatus.QUEUED | GlobalFeatureViewProposalStatus.DONE:
                        return True
                return False
            case GlobalFeatureViewProposalStatus.QUEUED:
                match next_:
                    case GlobalFeatureViewProposalStatus.DONE:
                        return True
                return False
            case GlobalFeatureViewProposalStatus.RUNNING:
                return next_ == GlobalFeatureViewProposalStatus.DONE
            case GlobalFeatureViewProposalStatus.DONE:
                match next_:
                    case GlobalFeatureViewProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalFeatureViewProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global feature view proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> GlobalFeatureViewProposal:
        return GlobalFeatureViewProposal(
            code=self.code,
            name=self.name,
            segment=self.segment,
            attempts=self.attempts,
            unit=self.unit,
            reviewer=self.reviewer,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_global_feature_view_proposal(code: str, name: str) -> GlobalFeatureViewProposal:
    """Starts a global feature view proposal in status new."""
    return GlobalFeatureViewProposal(
        code=code,
        name=name,
        segment="",
        attempts=0,
        unit="",
        reviewer="",
        region="",
        status=GlobalFeatureViewProposalStatus.NEW,
    )


class GlobalFeatureViewProposalRule(Protocol):
    """A rule a global feature view proposal must pass. Check returns its problems, or none."""

    def check(self, item: GlobalFeatureViewProposal) -> list[str]: ...


@dataclass
class GlobalFeatureViewProposalRequiredUnitRule:
    message: str

    def check(self, item: GlobalFeatureViewProposal) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalFeatureViewProposalCodePrefixRule:
    prefix: str

    def check(self, item: GlobalFeatureViewProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalFeatureViewProposalRequiredCodeRule:
    message: str

    def check(self, item: GlobalFeatureViewProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalFeatureViewProposalUnitLengthRule:
    max_length: int

    def check(self, item: GlobalFeatureViewProposal) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalFeatureViewProposalRequiredNameRule:
    message: str

    def check(self, item: GlobalFeatureViewProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalFeatureViewProposalRequiredSegmentRule:
    message: str

    def check(self, item: GlobalFeatureViewProposal) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalFeatureViewProposalValidator:
    """Runs every rule of a global feature view proposal."""

    rules: list[GlobalFeatureViewProposalRule]

    def validate(self, item: GlobalFeatureViewProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalFeatureViewProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalFeatureViewProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_feature_view_proposal_validator() -> GlobalFeatureViewProposalValidator:
    return GlobalFeatureViewProposalValidator(
        rules=[GlobalFeatureViewProposalRequiredUnitRule(message="global feature view proposal needs an entry"), GlobalFeatureViewProposalCodePrefixRule(prefix="OPS"), GlobalFeatureViewProposalRequiredCodeRule(message="global feature view proposal needs this field"), GlobalFeatureViewProposalUnitLengthRule(max_length=64), GlobalFeatureViewProposalRequiredNameRule(message="global feature view proposal needs this field"), GlobalFeatureViewProposalRequiredSegmentRule(message="global feature view proposal needs a value")],
    )


class GlobalFeatureViewProposalStore(Protocol):
    """Keeps global feature view proposals by code."""

    def find(self, code: str) -> GlobalFeatureViewProposal | None: ...

    def save(self, item: GlobalFeatureViewProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalFeatureViewProposal]: ...


@dataclass
class MemoryGlobalFeatureViewProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalFeatureViewProposal]
    order: list[str]

    def find(self, code: str) -> GlobalFeatureViewProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalFeatureViewProposal) -> None:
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

    def list(self) -> list[GlobalFeatureViewProposal]:
        out: list[GlobalFeatureViewProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_feature_view_proposal_store() -> GlobalFeatureViewProposalStore:
    return MemoryGlobalFeatureViewProposalStore(items={}, order=[])


@dataclass
class CachedGlobalFeatureViewProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalFeatureViewProposalStore
    entries: dict[str, GlobalFeatureViewProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalFeatureViewProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalFeatureViewProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalFeatureViewProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalFeatureViewProposal]:
        return self.inner.list()


def new_cached_global_feature_view_proposal_store(
    inner: MemoryGlobalFeatureViewProposalStore,
    ttl: int,
    clock: Clock,
) -> GlobalFeatureViewProposalStore:
    return CachedGlobalFeatureViewProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalFeatureViewProposalQuery:
    """Selects global feature view proposals. Empty fields match all."""

    segment: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalFeatureViewProposal) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalFeatureViewProposal]) -> list[GlobalFeatureViewProposal]:
        matched: list[GlobalFeatureViewProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_feature_view_proposals(
    store: GlobalFeatureViewProposalStore,
    query: GlobalFeatureViewProposalQuery,
) -> list[GlobalFeatureViewProposal]:
    return query.apply(store.list())


@dataclass
class GlobalFeatureViewProposalView:
    """How screens and exports show a global feature view proposal."""

    code_text: str
    name: str
    segment: str
    attempts_text: str
    unit: str
    reviewer: str
    region_text: str
    status_label: str


def to_global_feature_view_proposal_view(item: GlobalFeatureViewProposal) -> GlobalFeatureViewProposalView:
    return GlobalFeatureViewProposalView(
        code_text=item.code,
        name=item.name,
        segment=item.segment,
        attempts_text=str(item.attempts),
        unit=item.unit,
        reviewer=item.reviewer,
        region_text=truncate(item.region, 120),
        status_label=f"{item.status}".upper(),
    )


def to_global_feature_view_proposal_views(
    items: list[GlobalFeatureViewProposal],
) -> list[GlobalFeatureViewProposalView]:
    views: list[GlobalFeatureViewProposalView] = []
    for item in items:
        views.append(to_global_feature_view_proposal_view(item))
    return views


def sum_global_feature_view_proposal_view(view: GlobalFeatureViewProposalView) -> float:
    parsed_attempts = int(view.attempts_text)
    return float(parsed_attempts)


@dataclass
class GlobalFeatureViewProposalCoordinator:
    """Moves global feature view proposals through their life cycle and keeps a journal of what it did."""

    store: GlobalFeatureViewProposalStore
    validator: GlobalFeatureViewProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global feature view proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalFeatureViewProposalStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global feature view proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalFeatureViewProposalStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_global_feature_view_proposal_coordinator(
    store: GlobalFeatureViewProposalStore,
    clock: Clock,
) -> GlobalFeatureViewProposalCoordinator:
    return GlobalFeatureViewProposalCoordinator(
        store=store,
        validator=default_global_feature_view_proposal_validator(),
        clock=clock,
        journal=[],
    )


def global_feature_view_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_feature_view_proposal(score: float) -> str:
    """Names the band a global feature view proposal score falls in."""
    if score < 6.1:
        return "ok"
    if score < 24.4:
        return "high"
    if score < 34.9:
        return "elevated"
    if score < 43.0:
        return "critical"
    return "minimal"
