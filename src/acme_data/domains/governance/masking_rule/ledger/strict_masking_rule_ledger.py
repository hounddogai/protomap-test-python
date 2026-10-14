"""Strict masking rule ledgers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictMaskingRuleLedgerStatus(StrEnum):
    """Where a strict masking rule ledger is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictMaskingRuleLedger:
    """A strict masking rule ledger. Its code is unique within a tenant."""

    code: str
    label: str
    weight: float
    checksum: str
    score: float
    notes: str
    title: str
    discount: float
    unit: str
    status: StrictMaskingRuleLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMaskingRuleLedgerStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictMaskingRuleLedgerStatus) -> bool:
        match self.status:
            case StrictMaskingRuleLedgerStatus.PLANNED:
                return next_ == StrictMaskingRuleLedgerStatus.SCHEDULED or next_ == StrictMaskingRuleLedgerStatus.CANCELLED
            case StrictMaskingRuleLedgerStatus.SCHEDULED:
                match next_:
                    case StrictMaskingRuleLedgerStatus.CANCELLED:
                        return True
                return False
            case StrictMaskingRuleLedgerStatus.IN_PROGRESS:
                return next_ == StrictMaskingRuleLedgerStatus.COMPLETED or next_ == StrictMaskingRuleLedgerStatus.CANCELLED
            case StrictMaskingRuleLedgerStatus.COMPLETED:
                match next_:
                    case StrictMaskingRuleLedgerStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMaskingRuleLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict masking rule ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(self.score + self.weight, 2)

    def copy(self) -> StrictMaskingRuleLedger:
        return StrictMaskingRuleLedger(
            code=self.code,
            label=self.label,
            weight=self.weight,
            checksum=self.checksum,
            score=self.score,
            notes=self.notes,
            title=self.title,
            discount=self.discount,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_masking_rule_ledger(code: str, label: str) -> StrictMaskingRuleLedger:
    """Starts a strict masking rule ledger in status planned."""
    return StrictMaskingRuleLedger(
        code=code,
        label=label,
        weight=0.0,
        checksum="",
        score=0.0,
        notes="",
        title="",
        discount=0.0,
        unit="",
        status=StrictMaskingRuleLedgerStatus.PLANNED,
    )


class StrictMaskingRuleLedgerRule(Protocol):
    """A rule a strict masking rule ledger must pass. Check returns its problems, or none."""

    def check(self, item: StrictMaskingRuleLedger) -> list[str]: ...


@dataclass
class StrictMaskingRuleLedgerNotesLengthRule:
    max_length: int

    def check(self, item: StrictMaskingRuleLedger) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMaskingRuleLedgerDiscountRangeRule:
    min: float
    max: float

    def check(self, item: StrictMaskingRuleLedger) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class StrictMaskingRuleLedgerAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: StrictMaskingRuleLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is inconsistent"]
        return []


@dataclass
class StrictMaskingRuleLedgerValidator:
    """Runs every rule of a strict masking rule ledger."""

    rules: list[StrictMaskingRuleLedgerRule]

    def validate(self, item: StrictMaskingRuleLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictMaskingRuleLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMaskingRuleLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_masking_rule_ledger_validator() -> StrictMaskingRuleLedgerValidator:
    return StrictMaskingRuleLedgerValidator(
        rules=[StrictMaskingRuleLedgerNotesLengthRule(max_length=80), StrictMaskingRuleLedgerDiscountRangeRule(min=7.6, max=4734.2), StrictMaskingRuleLedgerAllowedChecksumRule(allowed=["capped"])],
    )


class StrictMaskingRuleLedgerStore(Protocol):
    """Keeps strict masking rule ledgers by code."""

    def find(self, code: str) -> StrictMaskingRuleLedger | None: ...

    def save(self, item: StrictMaskingRuleLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMaskingRuleLedger]: ...


@dataclass
class MemoryStrictMaskingRuleLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMaskingRuleLedger]
    order: list[str]

    def find(self, code: str) -> StrictMaskingRuleLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMaskingRuleLedger) -> None:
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

    def list(self) -> list[StrictMaskingRuleLedger]:
        out: list[StrictMaskingRuleLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_masking_rule_ledger_store() -> StrictMaskingRuleLedgerStore:
    return MemoryStrictMaskingRuleLedgerStore(items={}, order=[])


@dataclass
class CachedStrictMaskingRuleLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMaskingRuleLedgerStore
    entries: dict[str, StrictMaskingRuleLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMaskingRuleLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMaskingRuleLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMaskingRuleLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMaskingRuleLedger]:
        return self.inner.list()


def new_cached_strict_masking_rule_ledger_store(
    inner: MemoryStrictMaskingRuleLedgerStore,
    ttl: int,
    clock: Clock,
) -> StrictMaskingRuleLedgerStore:
    return CachedStrictMaskingRuleLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMaskingRuleLedgerQuery:
    """Selects strict masking rule ledgers. Empty fields match all."""

    unit: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMaskingRuleLedger) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMaskingRuleLedger]) -> list[StrictMaskingRuleLedger]:
        matched: list[StrictMaskingRuleLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_masking_rule_ledgers(
    store: StrictMaskingRuleLedgerStore,
    query: StrictMaskingRuleLedgerQuery,
) -> list[StrictMaskingRuleLedger]:
    return query.apply(store.list())


@dataclass
class StrictMaskingRuleLedgerView:
    """How screens and exports show a strict masking rule ledger."""

    code_text: str
    label: str
    weight: str
    checksum_text: str
    score: str
    notes: str
    title_text: str
    discount: str
    unit: str
    status_label: str


def to_strict_masking_rule_ledger_view(item: StrictMaskingRuleLedger) -> StrictMaskingRuleLedgerView:
    return StrictMaskingRuleLedgerView(
        code_text=item.code,
        label=item.label,
        weight=format(item.weight, ".2f"),
        checksum_text=truncate(item.checksum, 40),
        score=format(item.score, ".2f"),
        notes=item.notes,
        title_text=item.title,
        discount=format(item.discount, ".2f"),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_strict_masking_rule_ledger_views(items: list[StrictMaskingRuleLedger]) -> list[StrictMaskingRuleLedgerView]:
    views: list[StrictMaskingRuleLedgerView] = []
    for item in items:
        views.append(to_strict_masking_rule_ledger_view(item))
    return views


def sum_strict_masking_rule_ledger_view(view: StrictMaskingRuleLedgerView) -> float:
    parsed_weight = float(view.weight)
    parsed_score = float(view.score)
    parsed_discount = float(view.discount)
    return parsed_weight + parsed_score + parsed_discount


@dataclass
class StrictMaskingRuleLedgerManager:
    """Moves strict masking rule ledgers through their life cycle and keeps a journal of what it did."""

    store: StrictMaskingRuleLedgerStore
    validator: StrictMaskingRuleLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict masking rule ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictMaskingRuleLedgerStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict masking rule ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictMaskingRuleLedgerStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_strict_masking_rule_ledger_manager(
    store: StrictMaskingRuleLedgerStore,
    clock: Clock,
) -> StrictMaskingRuleLedgerManager:
    return StrictMaskingRuleLedgerManager(
        store=store,
        validator=default_strict_masking_rule_ledger_validator(),
        clock=clock,
        journal=[],
    )


def probe_strict_masking_rule_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-masking-rule-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_masking_rule_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16924.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16924.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_masking_rule_ledger_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_strict_masking_rule_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
