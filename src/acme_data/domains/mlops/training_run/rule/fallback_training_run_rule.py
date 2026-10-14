"""Fallback training run rules: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackTrainingRunRuleStatus(StrEnum):
    """Where a fallback training run rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FallbackTrainingRunRule:
    """One fallback training run rule, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    reviewer: str
    notes: str
    summary: str
    description: str
    amount: float
    status: FallbackTrainingRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackTrainingRunRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FallbackTrainingRunRuleStatus) -> bool:
        match self.status:
            case FallbackTrainingRunRuleStatus.PLANNED:
                return next_ == FallbackTrainingRunRuleStatus.IN_PROGRESS or next_ == FallbackTrainingRunRuleStatus.COMPLETED
            case FallbackTrainingRunRuleStatus.SCHEDULED:
                match next_:
                    case FallbackTrainingRunRuleStatus.CANCELLED:
                        return True
                return False
            case FallbackTrainingRunRuleStatus.IN_PROGRESS:
                return next_ == FallbackTrainingRunRuleStatus.COMPLETED
            case FallbackTrainingRunRuleStatus.COMPLETED:
                match next_:
                    case FallbackTrainingRunRuleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackTrainingRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback training run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'fallback training run rule'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> FallbackTrainingRunRule:
        return FallbackTrainingRunRule(
            code=self.code,
            label=self.label,
            channel=self.channel,
            reviewer=self.reviewer,
            notes=self.notes,
            summary=self.summary,
            description=self.description,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_training_run_rule(code: str, label: str) -> FallbackTrainingRunRule:
    """Starts a fallback training run rule in status planned."""
    return FallbackTrainingRunRule(
        code=code,
        label=label,
        channel="",
        reviewer="",
        notes="",
        summary="",
        description="",
        amount=0.0,
        status=FallbackTrainingRunRuleStatus.PLANNED,
    )


class FallbackTrainingRunRuleRule(Protocol):
    """A rule a fallback training run rule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackTrainingRunRule) -> list[str]: ...


@dataclass
class FallbackTrainingRunRuleAmountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackTrainingRunRule) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class FallbackTrainingRunRuleReviewerLengthRule:
    max_length: int

    def check(self, item: FallbackTrainingRunRule) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackTrainingRunRuleRequiredChannelRule:
    message: str

    def check(self, item: FallbackTrainingRunRule) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackTrainingRunRuleCodeLengthRule:
    max_length: int

    def check(self, item: FallbackTrainingRunRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackTrainingRunRuleValidator:
    """Runs every rule of a fallback training run rule."""

    rules: list[FallbackTrainingRunRuleRule]

    def validate(self, item: FallbackTrainingRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackTrainingRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackTrainingRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_training_run_rule_validator() -> FallbackTrainingRunRuleValidator:
    return FallbackTrainingRunRuleValidator(
        rules=[FallbackTrainingRunRuleAmountRangeRule(min=2.1, max=354.1), FallbackTrainingRunRuleReviewerLengthRule(max_length=64), FallbackTrainingRunRuleRequiredChannelRule(message="fallback training run rule needs an entry"), FallbackTrainingRunRuleCodeLengthRule(max_length=3600)],
    )


class FallbackTrainingRunRuleStore(Protocol):
    """Keeps fallback training run rules by code."""

    def find(self, code: str) -> FallbackTrainingRunRule | None: ...

    def save(self, item: FallbackTrainingRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackTrainingRunRule]: ...


@dataclass
class MemoryFallbackTrainingRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackTrainingRunRule]
    order: list[str]

    def find(self, code: str) -> FallbackTrainingRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackTrainingRunRule) -> None:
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

    def list(self) -> list[FallbackTrainingRunRule]:
        out: list[FallbackTrainingRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_training_run_rule_store() -> FallbackTrainingRunRuleStore:
    return MemoryFallbackTrainingRunRuleStore(items={}, order=[])


@dataclass
class CachedFallbackTrainingRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackTrainingRunRuleStore
    entries: dict[str, FallbackTrainingRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackTrainingRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackTrainingRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackTrainingRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackTrainingRunRule]:
        return self.inner.list()


def new_cached_fallback_training_run_rule_store(
    inner: MemoryFallbackTrainingRunRuleStore,
    ttl: int,
    clock: Clock,
) -> FallbackTrainingRunRuleStore:
    return CachedFallbackTrainingRunRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackTrainingRunRuleQuery:
    """Selects fallback training run rules. Empty fields match all."""

    channel: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackTrainingRunRule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackTrainingRunRule]) -> list[FallbackTrainingRunRule]:
        matched: list[FallbackTrainingRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_training_run_rules(
    store: FallbackTrainingRunRuleStore,
    query: FallbackTrainingRunRuleQuery,
) -> list[FallbackTrainingRunRule]:
    return query.apply(store.list())


@dataclass
class FallbackTrainingRunRuleReport:
    """Totals of fallback training run rules by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_fallback_training_run_rule_report(
    title: str,
    items: list[FallbackTrainingRunRule],
    clock: Clock,
) -> FallbackTrainingRunRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackTrainingRunRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_training_run_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65641.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65641.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_fallback_training_run_rule(score: float) -> str:
    """Names the band a fallback training run rule score falls in."""
    if score < 19.3:
        return "medium"
    if score < 33.8:
        return "high"
    return "watch"


def normalize_fallback_training_run_rule_code(code: str) -> str:
    """Puts a fallback training run rule code in its canonical FTRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FTRR-"):
        return clean
    return f"FTRR-{clean.replace(' ', '-')}"
