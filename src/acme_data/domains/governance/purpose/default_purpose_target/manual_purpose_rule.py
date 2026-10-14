"""Manual purpose rules: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualPurposeRuleStatus(StrEnum):
    """Where a manual purpose rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualPurposeRule:
    """A manual purpose rule as the purpose team keeps it."""

    code: str
    title: str
    sample_rate: float
    budget: float
    retries: int
    ceiling: float
    row_count: int
    status: ManualPurposeRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualPurposeRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualPurposeRuleStatus) -> bool:
        match self.status:
            case ManualPurposeRuleStatus.OPEN:
                match next_:
                    case ManualPurposeRuleStatus.REOPENED:
                        return True
                return False
            case ManualPurposeRuleStatus.IN_REVIEW:
                return next_ == ManualPurposeRuleStatus.REOPENED or next_ == ManualPurposeRuleStatus.ARCHIVED
            case ManualPurposeRuleStatus.RESOLVED:
                match next_:
                    case ManualPurposeRuleStatus.REOPENED | ManualPurposeRuleStatus.ARCHIVED:
                        return True
                return False
            case ManualPurposeRuleStatus.REOPENED:
                match next_:
                    case ManualPurposeRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualPurposeRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual purpose rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(self.sample_rate * float(self.retries), 2)

    def copy(self) -> ManualPurposeRule:
        return ManualPurposeRule(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            budget=self.budget,
            retries=self.retries,
            ceiling=self.ceiling,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_purpose_rule(code: str, title: str) -> ManualPurposeRule:
    """Starts a manual purpose rule in status open."""
    return ManualPurposeRule(
        code=code,
        title=title,
        sample_rate=0.0,
        budget=0.0,
        retries=0,
        ceiling=0.0,
        row_count=0,
        status=ManualPurposeRuleStatus.OPEN,
    )


class ManualPurposeRuleRule(Protocol):
    """A rule a manual purpose rule must pass. Check returns its problems, or none."""

    def check(self, item: ManualPurposeRule) -> list[str]: ...


@dataclass
class ManualPurposeRuleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ManualPurposeRule) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualPurposeRuleRequiredCodeRule:
    message: str

    def check(self, item: ManualPurposeRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualPurposeRuleCodeLengthRule:
    max_length: int

    def check(self, item: ManualPurposeRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualPurposeRuleValidator:
    """Runs every rule of a manual purpose rule."""

    rules: list[ManualPurposeRuleRule]

    def validate(self, item: ManualPurposeRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualPurposeRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualPurposeRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_purpose_rule_validator() -> ManualPurposeRuleValidator:
    return ManualPurposeRuleValidator(
        rules=[ManualPurposeRuleCeilingRangeRule(min=5.7, max=2927.4), ManualPurposeRuleRequiredCodeRule(message="manual purpose rule needs this field"), ManualPurposeRuleCodeLengthRule(max_length=16)],
    )


class ManualPurposeRuleStore(Protocol):
    """Keeps manual purpose rules by code."""

    def find(self, code: str) -> ManualPurposeRule | None: ...

    def save(self, item: ManualPurposeRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualPurposeRule]: ...


@dataclass
class MemoryManualPurposeRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualPurposeRule]
    order: list[str]

    def find(self, code: str) -> ManualPurposeRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualPurposeRule) -> None:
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

    def list(self) -> list[ManualPurposeRule]:
        out: list[ManualPurposeRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_purpose_rule_store() -> ManualPurposeRuleStore:
    return MemoryManualPurposeRuleStore(items={}, order=[])


@dataclass
class CachedManualPurposeRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualPurposeRuleStore
    entries: dict[str, ManualPurposeRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualPurposeRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualPurposeRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualPurposeRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualPurposeRule]:
        return self.inner.list()


def new_cached_manual_purpose_rule_store(
    inner: MemoryManualPurposeRuleStore,
    ttl: int,
    clock: Clock,
) -> ManualPurposeRuleStore:
    return CachedManualPurposeRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualPurposeRuleQuery:
    """Selects manual purpose rules. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualPurposeRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualPurposeRule]) -> list[ManualPurposeRule]:
        matched: list[ManualPurposeRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_purpose_rules(
    store: ManualPurposeRuleStore,
    query: ManualPurposeRuleQuery,
) -> list[ManualPurposeRule]:
    return query.apply(store.list())


@dataclass
class ManualPurposeRuleReport:
    """Totals of manual purpose rules by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_manual_purpose_rule_report(
    title: str,
    items: list[ManualPurposeRule],
    clock: Clock,
) -> ManualPurposeRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualPurposeRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualPurposeRuleDesk:
    """Moves manual purpose rules through their life cycle and keeps a journal of what it did."""

    store: ManualPurposeRuleStore
    validator: ManualPurposeRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual purpose rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualPurposeRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual purpose rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualPurposeRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_manual_purpose_rule_desk(store: ManualPurposeRuleStore, clock: Clock) -> ManualPurposeRuleDesk:
    return ManualPurposeRuleDesk(
        store=store,
        validator=default_manual_purpose_rule_validator(),
        clock=clock,
        journal=[],
    )


def manual_purpose_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def manual_purpose_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81662.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81662.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_manual_purpose_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-purpose-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_purpose_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
