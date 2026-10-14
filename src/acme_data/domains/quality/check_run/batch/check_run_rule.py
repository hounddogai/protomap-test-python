"""Check run rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CheckRunRuleStatus(StrEnum):
    """Where a check run rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CheckRunRule:
    """The record of a check run rule and its current status."""

    code: str
    label: str
    discount: float
    budget: float
    grace_days: int
    segment: str
    ratio: float
    category: str
    weight: float
    description: str
    status: CheckRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CheckRunRuleStatus) -> bool:
        match self.status:
            case CheckRunRuleStatus.PLANNED:
                match next_:
                    case CheckRunRuleStatus.SCHEDULED | CheckRunRuleStatus.COMPLETED:
                        return True
                return False
            case CheckRunRuleStatus.SCHEDULED:
                return next_ == CheckRunRuleStatus.COMPLETED
            case CheckRunRuleStatus.IN_PROGRESS:
                return next_ == CheckRunRuleStatus.COMPLETED
            case CheckRunRuleStatus.COMPLETED:
                match next_:
                    case CheckRunRuleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'check run rule'} {self.code}"

    def net_total(self) -> float:
        return round(self.weight * self.budget, 2)

    def copy(self) -> CheckRunRule:
        return CheckRunRule(
            code=self.code,
            label=self.label,
            discount=self.discount,
            budget=self.budget,
            grace_days=self.grace_days,
            segment=self.segment,
            ratio=self.ratio,
            category=self.category,
            weight=self.weight,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_check_run_rule(code: str, label: str) -> CheckRunRule:
    """Starts a check run rule in status planned."""
    return CheckRunRule(
        code=code,
        label=label,
        discount=0.0,
        budget=0.0,
        grace_days=0,
        segment="",
        ratio=0.0,
        category="",
        weight=0.0,
        description="",
        status=CheckRunRuleStatus.PLANNED,
    )


class CheckRunRuleRule(Protocol):
    """A rule a check run rule must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunRule) -> list[str]: ...


@dataclass
class CheckRunRuleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunRule) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunRuleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CheckRunRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class CheckRunRuleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunRule) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class CheckRunRuleCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunRuleValidator:
    """Runs every rule of a check run rule."""

    rules: list[CheckRunRuleRule]

    def validate(self, item: CheckRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_rule_validator() -> CheckRunRuleValidator:
    return CheckRunRuleValidator(
        rules=[CheckRunRuleGraceDaysRangeRule(min=64, max=64), CheckRunRuleAllowedLabelRule(allowed=[]), CheckRunRuleDiscountRangeRule(min=3.8, max=3001.6), CheckRunRuleCodeLengthRule(max_length=86400)],
    )


class CheckRunRuleStore(Protocol):
    """Keeps check run rules by code."""

    def find(self, code: str) -> CheckRunRule | None: ...

    def save(self, item: CheckRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunRule]: ...


@dataclass
class MemoryCheckRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunRule]
    order: list[str]

    def find(self, code: str) -> CheckRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunRule) -> None:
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

    def list(self) -> list[CheckRunRule]:
        out: list[CheckRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_rule_store() -> CheckRunRuleStore:
    return MemoryCheckRunRuleStore(items={}, order=[])


@dataclass
class CachedCheckRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunRuleStore
    entries: dict[str, CheckRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunRule]:
        return self.inner.list()


def new_cached_check_run_rule_store(inner: MemoryCheckRunRuleStore, ttl: int, clock: Clock) -> CheckRunRuleStore:
    return CachedCheckRunRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunRuleQuery:
    """Selects check run rules. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunRule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunRule]) -> list[CheckRunRule]:
        matched: list[CheckRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_rules(store: CheckRunRuleStore, query: CheckRunRuleQuery) -> list[CheckRunRule]:
    return query.apply(store.list())


@dataclass
class CheckRunRuleView:
    """How screens and exports show a check run rule."""

    code_text: str
    label: str
    discount: str
    budget: str
    grace_days_text: str
    segment: str
    ratio: str
    category: str
    weight: str
    description: str
    status_label: str


def to_check_run_rule_view(item: CheckRunRule) -> CheckRunRuleView:
    return CheckRunRuleView(
        code_text=item.code,
        label=item.label,
        discount=format(item.discount, ".2f"),
        budget=format(item.budget, ".2f"),
        grace_days_text=str(item.grace_days),
        segment=truncate(item.segment, 40),
        ratio=format(item.ratio, ".2f"),
        category=item.category,
        weight=format(item.weight, ".2f"),
        description=truncate(item.description, 80),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_rule_views(items: list[CheckRunRule]) -> list[CheckRunRuleView]:
    views: list[CheckRunRuleView] = []
    for item in items:
        views.append(to_check_run_rule_view(item))
    return views


def sum_check_run_rule_view(view: CheckRunRuleView) -> float:
    parsed_discount = float(view.discount)
    parsed_budget = float(view.budget)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_discount + parsed_budget + float(parsed_grace_days)


@dataclass
class CheckRunRuleCoordinator:
    """Moves check run rules through their life cycle and keeps a journal of what it did."""

    store: CheckRunRuleStore
    validator: CheckRunRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunRuleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunRuleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_check_run_rule_coordinator(store: CheckRunRuleStore, clock: Clock) -> CheckRunRuleCoordinator:
    return CheckRunRuleCoordinator(
        store=store,
        validator=default_check_run_rule_validator(),
        clock=clock,
        journal=[],
    )


def classify_check_run_rule(score: float) -> str:
    """Names the band a check run rule score falls in."""
    if score < 42.7:
        return "ok"
    if score < 67.3:
        return "low"
    return "watch"


def probe_check_run_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
