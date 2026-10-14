"""Notebook policies: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class NotebookPolicyStatus(StrEnum):
    """Where a notebook policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class NotebookPolicy:
    """A notebook policy as the notebook team keeps it."""

    code: str
    label: str
    score: float
    pinned: bool
    model_id: str
    reviewer: str
    maximum: float
    archived: bool
    dataset_id: str
    freshness_hours: int
    status: NotebookPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: NotebookPolicyStatus) -> bool:
        match self.status:
            case NotebookPolicyStatus.PROPOSED:
                return next_ == NotebookPolicyStatus.APPROVED or next_ == NotebookPolicyStatus.REJECTED
            case NotebookPolicyStatus.APPROVED:
                match next_:
                    case NotebookPolicyStatus.REJECTED | NotebookPolicyStatus.WITHDRAWN:
                        return True
                return False
            case NotebookPolicyStatus.REJECTED:
                match next_:
                    case NotebookPolicyStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(self.score + float(self.freshness_hours), 2)

    def copy(self) -> NotebookPolicy:
        return NotebookPolicy(
            code=self.code,
            label=self.label,
            score=self.score,
            pinned=self.pinned,
            model_id=self.model_id,
            reviewer=self.reviewer,
            maximum=self.maximum,
            archived=self.archived,
            dataset_id=self.dataset_id,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_notebook_policy(code: str, label: str) -> NotebookPolicy:
    """Starts a notebook policy in status proposed."""
    return NotebookPolicy(
        code=code,
        label=label,
        score=0.0,
        pinned=False,
        model_id="",
        reviewer="",
        maximum=0.0,
        archived=False,
        dataset_id="",
        freshness_hours=0,
        status=NotebookPolicyStatus.PROPOSED,
    )


class NotebookPolicyRule(Protocol):
    """A rule a notebook policy must pass. Check returns its problems, or none."""

    def check(self, item: NotebookPolicy) -> list[str]: ...


@dataclass
class NotebookPolicyAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: NotebookPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is not allowed"]
        return []


@dataclass
class NotebookPolicyPinnedGuardRule:
    limit: float

    def check(self, item: NotebookPolicy) -> list[str]:
        if item.pinned and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while pinned"]
        return []


@dataclass
class NotebookPolicyModelIdLengthRule:
    max_length: int

    def check(self, item: NotebookPolicy) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookPolicyValidator:
    """Runs every rule of a notebook policy."""

    rules: list[NotebookPolicyRule]

    def validate(self, item: NotebookPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_policy_validator() -> NotebookPolicyValidator:
    return NotebookPolicyValidator(
        rules=[NotebookPolicyAllowedDatasetIdRule(allowed=[]), NotebookPolicyPinnedGuardRule(limit=5.8), NotebookPolicyModelIdLengthRule(max_length=16)],
    )


class NotebookPolicyStore(Protocol):
    """Keeps notebook policies by code."""

    def find(self, code: str) -> NotebookPolicy | None: ...

    def save(self, item: NotebookPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookPolicy]: ...


@dataclass
class MemoryNotebookPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookPolicy]
    order: list[str]

    def find(self, code: str) -> NotebookPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookPolicy) -> None:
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

    def list(self) -> list[NotebookPolicy]:
        out: list[NotebookPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_policy_store() -> NotebookPolicyStore:
    return MemoryNotebookPolicyStore(items={}, order=[])


@dataclass
class CachedNotebookPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookPolicyStore
    entries: dict[str, NotebookPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookPolicy]:
        return self.inner.list()


def new_cached_notebook_policy_store(
    inner: MemoryNotebookPolicyStore,
    ttl: int,
    clock: Clock,
) -> NotebookPolicyStore:
    return CachedNotebookPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookPolicyQuery:
    """Selects notebook policies. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookPolicy]) -> list[NotebookPolicy]:
        matched: list[NotebookPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_policies(store: NotebookPolicyStore, query: NotebookPolicyQuery) -> list[NotebookPolicy]:
    return query.apply(store.list())


@dataclass
class NotebookPolicyView:
    """How screens and exports show a notebook policy."""

    code: str
    label: str
    score_text: str
    pinned: str
    model_id: str
    reviewer: str
    maximum_text: str
    archived: str
    dataset_id_text: str
    freshness_hours: str
    status_label: str


def to_notebook_policy_view(item: NotebookPolicy) -> NotebookPolicyView:
    return NotebookPolicyView(
        code=truncate(item.code, 64),
        label=item.label,
        score_text=format(item.score, ".2f"),
        pinned=f"{item.pinned}",
        model_id=truncate(item.model_id, 80),
        reviewer=truncate(item.reviewer, 80),
        maximum_text=format(item.maximum, ".2f"),
        archived=f"{item.archived}",
        dataset_id_text=item.dataset_id,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_policy_views(items: list[NotebookPolicy]) -> list[NotebookPolicyView]:
    views: list[NotebookPolicyView] = []
    for item in items:
        views.append(to_notebook_policy_view(item))
    return views


def sum_notebook_policy_view(view: NotebookPolicyView) -> float:
    parsed_score = float(view.score_text)
    parsed_maximum = float(view.maximum_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_score + parsed_maximum + float(parsed_freshness_hours)


@dataclass
class NotebookPolicyCoordinator:
    """Moves notebook policies through their life cycle and keeps a journal of what it did."""

    store: NotebookPolicyStore
    validator: NotebookPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookPolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookPolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_notebook_policy_coordinator(store: NotebookPolicyStore, clock: Clock) -> NotebookPolicyCoordinator:
    return NotebookPolicyCoordinator(
        store=store,
        validator=default_notebook_policy_validator(),
        clock=clock,
        journal=[],
    )


def probe_notebook_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def notebook_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23527.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23527.0:
            break
        spent += amount
        accepted += 1
    return accepted
