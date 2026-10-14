"""Dead letter windows: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterWindowStatus(StrEnum):
    """Where a dead letter window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeadLetterWindow:
    """A dead letter window. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    priority: int
    accuracy: float
    score: float
    status: DeadLetterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterWindowStatus) -> bool:
        match self.status:
            case DeadLetterWindowStatus.DRAFT:
                match next_:
                    case DeadLetterWindowStatus.PENDING | DeadLetterWindowStatus.SUSPENDED:
                        return True
                return False
            case DeadLetterWindowStatus.PENDING:
                match next_:
                    case DeadLetterWindowStatus.SUSPENDED:
                        return True
                return False
            case DeadLetterWindowStatus.ACTIVE:
                match next_:
                    case DeadLetterWindowStatus.SUSPENDED | DeadLetterWindowStatus.CLOSED:
                        return True
                return False
            case DeadLetterWindowStatus.SUSPENDED:
                match next_:
                    case DeadLetterWindowStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(self.budget * float(self.priority), 2)

    def copy(self) -> DeadLetterWindow:
        return DeadLetterWindow(
            code=self.code,
            label=self.label,
            budget=self.budget,
            priority=self.priority,
            accuracy=self.accuracy,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dead_letter_window(code: str, label: str) -> DeadLetterWindow:
    """Starts a dead letter window in status draft."""
    return DeadLetterWindow(
        code=code,
        label=label,
        budget=0.0,
        priority=0,
        accuracy=0.0,
        score=0.0,
        status=DeadLetterWindowStatus.DRAFT,
    )


class DeadLetterWindowRule(Protocol):
    """A rule a dead letter window must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterWindow) -> list[str]: ...


@dataclass
class DeadLetterWindowCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeadLetterWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class DeadLetterWindowRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterWindowValidator:
    """Runs every rule of a dead letter window."""

    rules: list[DeadLetterWindowRule]

    def validate(self, item: DeadLetterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_window_validator() -> DeadLetterWindowValidator:
    return DeadLetterWindowValidator(
        rules=[DeadLetterWindowCodePrefixRule(prefix="OPS"), DeadLetterWindowAllowedCodeRule(allowed=["primary"]), DeadLetterWindowRequiredCodeRule(message="dead letter window needs a value")],
    )


class DeadLetterWindowStore(Protocol):
    """Keeps dead letter windows by code."""

    def find(self, code: str) -> DeadLetterWindow | None: ...

    def save(self, item: DeadLetterWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterWindow]: ...


@dataclass
class MemoryDeadLetterWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterWindow]
    order: list[str]

    def find(self, code: str) -> DeadLetterWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterWindow) -> None:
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

    def list(self) -> list[DeadLetterWindow]:
        out: list[DeadLetterWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_window_store() -> DeadLetterWindowStore:
    return MemoryDeadLetterWindowStore(items={}, order=[])


@dataclass
class CachedDeadLetterWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterWindowStore
    entries: dict[str, DeadLetterWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterWindow]:
        return self.inner.list()


def new_cached_dead_letter_window_store(
    inner: MemoryDeadLetterWindowStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterWindowStore:
    return CachedDeadLetterWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterWindowQuery:
    """Selects dead letter windows. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterWindow]) -> list[DeadLetterWindow]:
        matched: list[DeadLetterWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_windows(store: DeadLetterWindowStore, query: DeadLetterWindowQuery) -> list[DeadLetterWindow]:
    return query.apply(store.list())


@dataclass
class DeadLetterWindowView:
    """How screens and exports show a dead letter window."""

    code: str
    label_text: str
    budget: str
    priority: str
    accuracy_text: str
    score_text: str
    status_label: str


def to_dead_letter_window_view(item: DeadLetterWindow) -> DeadLetterWindowView:
    return DeadLetterWindowView(
        code=item.code,
        label_text=item.label,
        budget=format(item.budget, ".2f"),
        priority=str(item.priority),
        accuracy_text=format(item.accuracy, ".2f"),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_window_views(items: list[DeadLetterWindow]) -> list[DeadLetterWindowView]:
    views: list[DeadLetterWindowView] = []
    for item in items:
        views.append(to_dead_letter_window_view(item))
    return views


def sum_dead_letter_window_view(view: DeadLetterWindowView) -> float:
    parsed_budget = float(view.budget)
    parsed_priority = int(view.priority)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_budget + float(parsed_priority) + parsed_accuracy


@dataclass
class DeadLetterWindowReport:
    """Totals of dead letter windows by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_dead_letter_window_report(
    title: str,
    items: list[DeadLetterWindow],
    clock: Clock,
) -> DeadLetterWindowReport:
    groups: dict[str, list[DeadLetterWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return DeadLetterWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dead_letter_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_dead_letter_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
