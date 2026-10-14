"""Topic ledgers: the record, its validation rules, stores, views, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.audit.dead_letter_audit import dead_letter_audit_weight
from acme_data.domains.streaming.dead_letter.audit.dead_letter_record import DeadLetterRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TopicLedgerStatus(StrEnum):
    """Where a topic ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TopicLedger:
    """The record of a topic ledger and its current status."""

    code: str
    label: str
    budget: float
    revision: int
    attributes: dict[str, str]
    accuracy: float
    grace_days: int
    status: TopicLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TopicLedgerStatus) -> bool:
        match self.status:
            case TopicLedgerStatus.PLANNED:
                return next_ == TopicLedgerStatus.SCHEDULED
            case TopicLedgerStatus.SCHEDULED:
                match next_:
                    case TopicLedgerStatus.CANCELLED:
                        return True
                return False
            case TopicLedgerStatus.IN_PROGRESS:
                match next_:
                    case TopicLedgerStatus.COMPLETED:
                        return True
                return False
            case TopicLedgerStatus.COMPLETED:
                match next_:
                    case TopicLedgerStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_volume(self) -> float:
        return round(float(self.revision) + self.budget, 2)

    def copy(self) -> TopicLedger:
        return TopicLedger(
            code=self.code,
            label=self.label,
            budget=self.budget,
            revision=self.revision,
            attributes=self.attributes,
            accuracy=self.accuracy,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_topic_ledger(code: str, label: str) -> TopicLedger:
    """Starts a topic ledger in status planned."""
    return TopicLedger(
        code=code,
        label=label,
        budget=0.0,
        revision=0,
        attributes={},
        accuracy=0.0,
        grace_days=0,
        status=TopicLedgerStatus.PLANNED,
    )


class TopicLedgerRule(Protocol):
    """A rule a topic ledger must pass. Check returns its problems, or none."""

    def check(self, item: TopicLedger) -> list[str]: ...


@dataclass
class TopicLedgerRequiredLabelRule:
    message: str

    def check(self, item: TopicLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicLedgerRequiredCodeRule:
    message: str

    def check(self, item: TopicLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicLedgerBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TopicLedger) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicLedgerLabelLengthRule:
    max_length: int

    def check(self, item: TopicLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicLedgerCodeLengthRule:
    max_length: int

    def check(self, item: TopicLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicLedgerRevisionRangeRule:
    min: int
    max: int

    def check(self, item: TopicLedger) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class TopicLedgerValidator:
    """Runs every rule of a topic ledger."""

    rules: list[TopicLedgerRule]

    def validate(self, item: TopicLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_ledger_validator() -> TopicLedgerValidator:
    return TopicLedgerValidator(
        rules=[TopicLedgerRequiredLabelRule(message="topic ledger needs this field"), TopicLedgerRequiredCodeRule(message="topic ledger needs an entry"), TopicLedgerBudgetRangeRule(min=7.5, max=2349.5), TopicLedgerLabelLengthRule(max_length=3600), TopicLedgerCodeLengthRule(max_length=64), TopicLedgerRevisionRangeRule(min=255, max=3600)],
    )


class TopicLedgerStore(Protocol):
    """Keeps topic ledgers by code."""

    def find(self, code: str) -> TopicLedger | None: ...

    def save(self, item: TopicLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicLedger]: ...


@dataclass
class MemoryTopicLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicLedger]
    order: list[str]

    def find(self, code: str) -> TopicLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicLedger) -> None:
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

    def list(self) -> list[TopicLedger]:
        out: list[TopicLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_ledger_store() -> TopicLedgerStore:
    return MemoryTopicLedgerStore(items={}, order=[])


@dataclass
class CachedTopicLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicLedgerStore
    entries: dict[str, TopicLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicLedger]:
        return self.inner.list()


def new_cached_topic_ledger_store(inner: MemoryTopicLedgerStore, ttl: int, clock: Clock) -> TopicLedgerStore:
    return CachedTopicLedgerStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicLedgerQuery:
    """Selects topic ledgers. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicLedger]) -> list[TopicLedger]:
        matched: list[TopicLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_ledgers(store: TopicLedgerStore, query: TopicLedgerQuery) -> list[TopicLedger]:
    return query.apply(store.list())


@dataclass
class TopicLedgerView:
    """How screens and exports show a topic ledger."""

    code: str
    label: str
    budget_text: str
    revision_text: str
    accuracy_text: str
    grace_days: str
    status_label: str


def to_topic_ledger_view(item: TopicLedger) -> TopicLedgerView:
    return TopicLedgerView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 120),
        budget_text=format(item.budget, ".2f"),
        revision_text=str(item.revision),
        accuracy_text=format(item.accuracy, ".2f"),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_topic_ledger_views(items: list[TopicLedger]) -> list[TopicLedgerView]:
    views: list[TopicLedgerView] = []
    for item in items:
        views.append(to_topic_ledger_view(item))
    return views


def sum_topic_ledger_view(view: TopicLedgerView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_revision = int(view.revision_text)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_budget + float(parsed_revision) + parsed_accuracy


@dataclass
class TopicLedgerCoordinator:
    """Moves topic ledgers through their life cycle and keeps a journal of what it did."""

    store: TopicLedgerStore
    validator: TopicLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicLedgerStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicLedgerStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_topic_ledger_coordinator(store: TopicLedgerStore, clock: Clock) -> TopicLedgerCoordinator:
    return TopicLedgerCoordinator(store=store, validator=default_topic_ledger_validator(), clock=clock, journal=[])


def topic_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_topic_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26106.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26106.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_dead_letter_records_for_ledger(items: list[DeadLetterRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_topic_ledgers_from_record(items: list[DeadLetterRecord]) -> list[TopicLedger]:
    out: list[TopicLedger] = []
    for item in items:
        derived = new_topic_ledger(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_topic_ledger(item: TopicLedger) -> float:
    return dead_letter_audit_weight(7, True)
