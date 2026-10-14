"""Manual expectation groups: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ManualExpectationGroupStatus(StrEnum):
    """Where a manual expectation group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualExpectationGroup:
    """The record of a manual expectation group and its current status."""

    code: str
    name: str
    retries: int
    budget: float
    attempts: int
    partition: str
    job_id: str
    status: ManualExpectationGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualExpectationGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualExpectationGroupStatus) -> bool:
        match self.status:
            case ManualExpectationGroupStatus.PROPOSED:
                match next_:
                    case ManualExpectationGroupStatus.WITHDRAWN:
                        return True
                return False
            case ManualExpectationGroupStatus.APPROVED:
                return next_ == ManualExpectationGroupStatus.REJECTED
            case ManualExpectationGroupStatus.REJECTED:
                return next_ == ManualExpectationGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualExpectationGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual expectation group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual expectation group'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.retries) * self.budget, 2)

    def copy(self) -> ManualExpectationGroup:
        return ManualExpectationGroup(
            code=self.code,
            name=self.name,
            retries=self.retries,
            budget=self.budget,
            attempts=self.attempts,
            partition=self.partition,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_expectation_group(code: str, name: str) -> ManualExpectationGroup:
    """Starts a manual expectation group in status proposed."""
    return ManualExpectationGroup(
        code=code,
        name=name,
        retries=0,
        budget=0.0,
        attempts=0,
        partition="",
        job_id="",
        status=ManualExpectationGroupStatus.PROPOSED,
    )


class ManualExpectationGroupRule(Protocol):
    """A rule a manual expectation group must pass. Check returns its problems, or none."""

    def check(self, item: ManualExpectationGroup) -> list[str]: ...


@dataclass
class ManualExpectationGroupRequiredPartitionRule:
    message: str

    def check(self, item: ManualExpectationGroup) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExpectationGroupRequiredNameRule:
    message: str

    def check(self, item: ManualExpectationGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualExpectationGroupCodeLengthRule:
    max_length: int

    def check(self, item: ManualExpectationGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualExpectationGroupValidator:
    """Runs every rule of a manual expectation group."""

    rules: list[ManualExpectationGroupRule]

    def validate(self, item: ManualExpectationGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualExpectationGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualExpectationGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_expectation_group_validator() -> ManualExpectationGroupValidator:
    return ManualExpectationGroupValidator(
        rules=[ManualExpectationGroupRequiredPartitionRule(message="manual expectation group needs an entry"), ManualExpectationGroupRequiredNameRule(message="manual expectation group needs this field"), ManualExpectationGroupCodeLengthRule(max_length=1000)],
    )


class ManualExpectationGroupStore(Protocol):
    """Keeps manual expectation groups by code."""

    def find(self, code: str) -> ManualExpectationGroup | None: ...

    def save(self, item: ManualExpectationGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualExpectationGroup]: ...


@dataclass
class MemoryManualExpectationGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualExpectationGroup]
    order: list[str]

    def find(self, code: str) -> ManualExpectationGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualExpectationGroup) -> None:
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

    def list(self) -> list[ManualExpectationGroup]:
        out: list[ManualExpectationGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_expectation_group_store() -> ManualExpectationGroupStore:
    return MemoryManualExpectationGroupStore(items={}, order=[])


@dataclass
class CachedManualExpectationGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualExpectationGroupStore
    entries: dict[str, ManualExpectationGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualExpectationGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualExpectationGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualExpectationGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualExpectationGroup]:
        return self.inner.list()


def new_cached_manual_expectation_group_store(
    inner: MemoryManualExpectationGroupStore,
    ttl: int,
    clock: Clock,
) -> ManualExpectationGroupStore:
    return CachedManualExpectationGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualExpectationGroupQuery:
    """Selects manual expectation groups. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualExpectationGroup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualExpectationGroup]) -> list[ManualExpectationGroup]:
        matched: list[ManualExpectationGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_expectation_groups(
    store: ManualExpectationGroupStore,
    query: ManualExpectationGroupQuery,
) -> list[ManualExpectationGroup]:
    return query.apply(store.list())


@dataclass
class ManualExpectationGroupView:
    """How screens and exports show a manual expectation group."""

    code: str
    name_text: str
    retries: str
    budget_text: str
    attempts: str
    partition: str
    job_id_text: str
    status_label: str


def to_manual_expectation_group_view(item: ManualExpectationGroup) -> ManualExpectationGroupView:
    return ManualExpectationGroupView(
        code=item.code,
        name_text=truncate(item.name, 80),
        retries=str(item.retries),
        budget_text=format(item.budget, ".2f"),
        attempts=str(item.attempts),
        partition=item.partition,
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_manual_expectation_group_views(items: list[ManualExpectationGroup]) -> list[ManualExpectationGroupView]:
    views: list[ManualExpectationGroupView] = []
    for item in items:
        views.append(to_manual_expectation_group_view(item))
    return views


def sum_manual_expectation_group_view(view: ManualExpectationGroupView) -> float:
    parsed_retries = int(view.retries)
    parsed_budget = float(view.budget_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_retries) + parsed_budget + float(parsed_attempts)


@dataclass
class ManualExpectationGroupService:
    """Moves manual expectation groups through their life cycle and keeps a journal of what it did."""

    store: ManualExpectationGroupStore
    validator: ManualExpectationGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual expectation group {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualExpectationGroupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual expectation group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualExpectationGroupStatus.WITHDRAWN)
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


def new_manual_expectation_group_service(
    store: ManualExpectationGroupStore,
    clock: Clock,
) -> ManualExpectationGroupService:
    return ManualExpectationGroupService(
        store=store,
        validator=default_manual_expectation_group_validator(),
        clock=clock,
        journal=[],
    )


def manual_expectation_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72581.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72581.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_expectation_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
