"""Default sync run proposals: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.mapping.primary_throttle_entry import primary_throttle_entry_bucket
from acme_data.domains.ingestion.throttle.mapping.throttle_mapping import ThrottleMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DefaultSyncRunProposalStatus(StrEnum):
    """Where a default sync run proposal is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultSyncRunProposal:
    """One default sync run proposal, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    tags: list[str]
    floor_value: float
    accuracy: float
    column: str
    retries: int
    title: str
    name: str
    weight: float
    status: DefaultSyncRunProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSyncRunProposalStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultSyncRunProposalStatus) -> bool:
        match self.status:
            case DefaultSyncRunProposalStatus.REQUESTED:
                return next_ == DefaultSyncRunProposalStatus.GRANTED or next_ == DefaultSyncRunProposalStatus.EXPIRED
            case DefaultSyncRunProposalStatus.GRANTED:
                match next_:
                    case DefaultSyncRunProposalStatus.EXPIRED:
                        return True
                return False
            case DefaultSyncRunProposalStatus.REVOKED:
                match next_:
                    case DefaultSyncRunProposalStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultSyncRunProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default sync run proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(self.weight + self.accuracy, 2)

    def copy(self) -> DefaultSyncRunProposal:
        return DefaultSyncRunProposal(
            code=self.code,
            label=self.label,
            segment=self.segment,
            tags=self.tags,
            floor_value=self.floor_value,
            accuracy=self.accuracy,
            column=self.column,
            retries=self.retries,
            title=self.title,
            name=self.name,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_sync_run_proposal(code: str, label: str) -> DefaultSyncRunProposal:
    """Starts a default sync run proposal in status requested."""
    return DefaultSyncRunProposal(
        code=code,
        label=label,
        segment="",
        tags=[],
        floor_value=0.0,
        accuracy=0.0,
        column="",
        retries=0,
        title="",
        name="",
        weight=0.0,
        status=DefaultSyncRunProposalStatus.REQUESTED,
    )


class DefaultSyncRunProposalRule(Protocol):
    """A rule a default sync run proposal must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSyncRunProposal) -> list[str]: ...


@dataclass
class DefaultSyncRunProposalRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSyncRunProposal) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSyncRunProposalColumnLengthRule:
    max_length: int

    def check(self, item: DefaultSyncRunProposal) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSyncRunProposalTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: DefaultSyncRunProposal) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class DefaultSyncRunProposalSegmentLengthRule:
    max_length: int

    def check(self, item: DefaultSyncRunProposal) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSyncRunProposalRequiredSegmentRule:
    message: str

    def check(self, item: DefaultSyncRunProposal) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSyncRunProposalValidator:
    """Runs every rule of a default sync run proposal."""

    rules: list[DefaultSyncRunProposalRule]

    def validate(self, item: DefaultSyncRunProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSyncRunProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSyncRunProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_sync_run_proposal_validator() -> DefaultSyncRunProposalValidator:
    return DefaultSyncRunProposalValidator(
        rules=[DefaultSyncRunProposalRetriesRangeRule(min=16, max=1000), DefaultSyncRunProposalColumnLengthRule(max_length=3600), DefaultSyncRunProposalTagsLimitRule(max_count=86400, banned=["capped", "pending", "global"]), DefaultSyncRunProposalSegmentLengthRule(max_length=3600), DefaultSyncRunProposalRequiredSegmentRule(message="default sync run proposal needs a value")],
    )


class DefaultSyncRunProposalStore(Protocol):
    """Keeps default sync run proposals by code."""

    def find(self, code: str) -> DefaultSyncRunProposal | None: ...

    def save(self, item: DefaultSyncRunProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSyncRunProposal]: ...


@dataclass
class MemoryDefaultSyncRunProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSyncRunProposal]
    order: list[str]

    def find(self, code: str) -> DefaultSyncRunProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSyncRunProposal) -> None:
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

    def list(self) -> list[DefaultSyncRunProposal]:
        out: list[DefaultSyncRunProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_sync_run_proposal_store() -> DefaultSyncRunProposalStore:
    return MemoryDefaultSyncRunProposalStore(items={}, order=[])


@dataclass
class CachedDefaultSyncRunProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSyncRunProposalStore
    entries: dict[str, DefaultSyncRunProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSyncRunProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSyncRunProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSyncRunProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSyncRunProposal]:
        return self.inner.list()


def new_cached_default_sync_run_proposal_store(
    inner: MemoryDefaultSyncRunProposalStore,
    ttl: int,
    clock: Clock,
) -> DefaultSyncRunProposalStore:
    return CachedDefaultSyncRunProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSyncRunProposalQuery:
    """Selects default sync run proposals. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSyncRunProposal) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSyncRunProposal]) -> list[DefaultSyncRunProposal]:
        matched: list[DefaultSyncRunProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_sync_run_proposals(
    store: DefaultSyncRunProposalStore,
    query: DefaultSyncRunProposalQuery,
) -> list[DefaultSyncRunProposal]:
    return query.apply(store.list())


class DefaultSyncRunProposalFactor(Protocol):
    """One step of the default sync run proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSyncRunProposal, value: float) -> float: ...


@dataclass
class CapDefaultSyncRunProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultSyncRunProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultSyncRunProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultSyncRunProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDefaultSyncRunProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultSyncRunProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultSyncRunProposalWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: DefaultSyncRunProposal, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class DefaultSyncRunProposalEngine:
    """Runs the default sync run proposal steps in order and keeps a trace of each."""

    steps: list[DefaultSyncRunProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultSyncRunProposal) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultSyncRunProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_sync_run_proposal_engine() -> DefaultSyncRunProposalEngine:
    return DefaultSyncRunProposalEngine(
        steps=[CapDefaultSyncRunProposalAdjuster(cap=21653.0), MinimumDefaultSyncRunProposalAdjuster(minimum=33.2), RoundingDefaultSyncRunProposalAdjuster(step=5.0), DefaultSyncRunProposalWeightOffsetAdjuster(weight=0.3)],
        trace=[],
        floor=3.9,
        ceiling=63258.5,
    )


@dataclass
class DefaultSyncRunProposalView:
    """How screens and exports show a default sync run proposal."""

    code: str
    label: str
    segment: str
    floor_value: str
    accuracy_text: str
    column_text: str
    retries: str
    title_text: str
    name: str
    weight: str
    status_label: str


def to_default_sync_run_proposal_view(item: DefaultSyncRunProposal) -> DefaultSyncRunProposalView:
    return DefaultSyncRunProposalView(
        code=truncate(item.code, 80),
        label=item.label,
        segment=item.segment,
        floor_value=format(item.floor_value, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        column_text=truncate(item.column, 120),
        retries=str(item.retries),
        title_text=truncate(item.title, 120),
        name=item.name,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_sync_run_proposal_views(items: list[DefaultSyncRunProposal]) -> list[DefaultSyncRunProposalView]:
    views: list[DefaultSyncRunProposalView] = []
    for item in items:
        views.append(to_default_sync_run_proposal_view(item))
    return views


def sum_default_sync_run_proposal_view(view: DefaultSyncRunProposalView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_accuracy = float(view.accuracy_text)
    parsed_retries = int(view.retries)
    return parsed_floor_value + parsed_accuracy + float(parsed_retries)


@dataclass
class DefaultSyncRunProposalDesk:
    """Moves default sync run proposals through their life cycle and keeps a journal of what it did."""

    store: DefaultSyncRunProposalStore
    validator: DefaultSyncRunProposalValidator
    clock: Clock
    journal: list[str]
    engine: DefaultSyncRunProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default sync run proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSyncRunProposalStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default sync run proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSyncRunProposalStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default sync run proposal {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_default_sync_run_proposal_desk(
    store: DefaultSyncRunProposalStore,
    clock: Clock,
) -> DefaultSyncRunProposalDesk:
    return DefaultSyncRunProposalDesk(
        store=store,
        validator=default_default_sync_run_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_default_sync_run_proposal_engine(),
    )


def default_sync_run_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def default_sync_run_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_default_sync_run_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_throttle_mappings_for_proposal(items: list[ThrottleMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_default_sync_run_proposals_from_mapping(items: list[ThrottleMapping]) -> list[DefaultSyncRunProposal]:
    out: list[DefaultSyncRunProposal] = []
    for item in items:
        derived = new_default_sync_run_proposal(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_default_sync_run_proposal(item: DefaultSyncRunProposal) -> str:
    return primary_throttle_entry_bucket(item.weighted_value())
