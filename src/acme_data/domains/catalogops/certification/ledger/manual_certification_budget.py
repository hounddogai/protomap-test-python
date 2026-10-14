"""Manual certification budgets: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class ManualCertificationBudgetStatus(StrEnum):
    """Where a manual certification budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualCertificationBudget:
    """One manual certification budget, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    column: str
    model_id: str
    contact_email: str
    limit: int
    source: str
    status: ManualCertificationBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCertificationBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualCertificationBudgetStatus) -> bool:
        match self.status:
            case ManualCertificationBudgetStatus.DRAFT:
                match next_:
                    case ManualCertificationBudgetStatus.SUSPENDED | ManualCertificationBudgetStatus.CLOSED:
                        return True
                return False
            case ManualCertificationBudgetStatus.PENDING:
                match next_:
                    case ManualCertificationBudgetStatus.CLOSED:
                        return True
                return False
            case ManualCertificationBudgetStatus.ACTIVE:
                return next_ == ManualCertificationBudgetStatus.SUSPENDED or next_ == ManualCertificationBudgetStatus.CLOSED
            case ManualCertificationBudgetStatus.SUSPENDED:
                match next_:
                    case ManualCertificationBudgetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualCertificationBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual certification budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual certification budget'} {self.code}"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> ManualCertificationBudget:
        return ManualCertificationBudget(
            code=self.code,
            title=self.title,
            notes=self.notes,
            column=self.column,
            model_id=self.model_id,
            contact_email=self.contact_email,
            limit=self.limit,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_certification_budget(code: str, title: str) -> ManualCertificationBudget:
    """Starts a manual certification budget in status draft."""
    return ManualCertificationBudget(
        code=code,
        title=title,
        notes="",
        column="",
        model_id="",
        contact_email="",
        limit=0,
        source="",
        status=ManualCertificationBudgetStatus.DRAFT,
    )


class ManualCertificationBudgetRule(Protocol):
    """A rule a manual certification budget must pass. Check returns its problems, or none."""

    def check(self, item: ManualCertificationBudget) -> list[str]: ...


@dataclass
class ManualCertificationBudgetCodePrefixRule:
    prefix: str

    def check(self, item: ManualCertificationBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualCertificationBudgetLimitRangeRule:
    min: int
    max: int

    def check(self, item: ManualCertificationBudget) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class ManualCertificationBudgetRequiredColumnRule:
    message: str

    def check(self, item: ManualCertificationBudget) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCertificationBudgetRequiredNotesRule:
    message: str

    def check(self, item: ManualCertificationBudget) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCertificationBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualCertificationBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class ManualCertificationBudgetTitleLengthRule:
    max_length: int

    def check(self, item: ManualCertificationBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCertificationBudgetValidator:
    """Runs every rule of a manual certification budget."""

    rules: list[ManualCertificationBudgetRule]

    def validate(self, item: ManualCertificationBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualCertificationBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCertificationBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_certification_budget_validator() -> ManualCertificationBudgetValidator:
    return ManualCertificationBudgetValidator(
        rules=[ManualCertificationBudgetCodePrefixRule(prefix="Q"), ManualCertificationBudgetLimitRangeRule(min=32, max=80), ManualCertificationBudgetRequiredColumnRule(message="manual certification budget needs this field"), ManualCertificationBudgetRequiredNotesRule(message="manual certification budget needs this field"), ManualCertificationBudgetAllowedCodeRule(allowed=["manual", "fallback"]), ManualCertificationBudgetTitleLengthRule(max_length=120)],
    )


class ManualCertificationBudgetStore(Protocol):
    """Keeps manual certification budgets by code."""

    def find(self, code: str) -> ManualCertificationBudget | None: ...

    def save(self, item: ManualCertificationBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCertificationBudget]: ...


@dataclass
class MemoryManualCertificationBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCertificationBudget]
    order: list[str]

    def find(self, code: str) -> ManualCertificationBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCertificationBudget) -> None:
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

    def list(self) -> list[ManualCertificationBudget]:
        out: list[ManualCertificationBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_certification_budget_store() -> ManualCertificationBudgetStore:
    return MemoryManualCertificationBudgetStore(items={}, order=[])


@dataclass
class CachedManualCertificationBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCertificationBudgetStore
    entries: dict[str, ManualCertificationBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCertificationBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCertificationBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCertificationBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCertificationBudget]:
        return self.inner.list()


def new_cached_manual_certification_budget_store(
    inner: MemoryManualCertificationBudgetStore,
    ttl: int,
    clock: Clock,
) -> ManualCertificationBudgetStore:
    return CachedManualCertificationBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCertificationBudgetQuery:
    """Selects manual certification budgets. Empty fields match all."""

    source: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCertificationBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCertificationBudget]) -> list[ManualCertificationBudget]:
        matched: list[ManualCertificationBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_certification_budgets(
    store: ManualCertificationBudgetStore,
    query: ManualCertificationBudgetQuery,
) -> list[ManualCertificationBudget]:
    return query.apply(store.list())


@dataclass
class ManualCertificationBudgetService:
    """Moves manual certification budgets through their life cycle and keeps a journal of what it did."""

    store: ManualCertificationBudgetStore
    validator: ManualCertificationBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualCertificationBudgetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual certification budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualCertificationBudgetStatus.CLOSED)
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


def new_manual_certification_budget_service(
    store: ManualCertificationBudgetStore,
    clock: Clock,
) -> ManualCertificationBudgetService:
    return ManualCertificationBudgetService(
        store=store,
        validator=default_manual_certification_budget_validator(),
        clock=clock,
        journal=[],
    )


def classify_manual_certification_budget(score: float) -> str:
    """Names the band a manual certification budget score falls in."""
    if score < 37.4:
        return "critical"
    if score < 47.8:
        return "watch"
    if score < 92.2:
        return "medium"
    return "high"


def merge_manual_certification_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_certification_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
