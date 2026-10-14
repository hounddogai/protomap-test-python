"""Notebook milestones: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class NotebookMilestoneStatus(StrEnum):
    """Where a notebook milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class NotebookMilestone:
    """The record of a notebook milestone and its current status."""

    code: str
    label: str
    unit: str
    threshold: float
    weight: float
    quantity: int
    cost: float
    channel: str
    status: NotebookMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: NotebookMilestoneStatus) -> bool:
        match self.status:
            case NotebookMilestoneStatus.IDLE:
                match next_:
                    case NotebookMilestoneStatus.WARMING:
                        return True
                return False
            case NotebookMilestoneStatus.WARMING:
                match next_:
                    case NotebookMilestoneStatus.DRAINING:
                        return True
                return False
            case NotebookMilestoneStatus.READY:
                match next_:
                    case NotebookMilestoneStatus.DRAINING:
                        return True
                return False
            case NotebookMilestoneStatus.DRAINING:
                return next_ == NotebookMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: NotebookMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.cost - self.threshold, 2)

    def copy(self) -> NotebookMilestone:
        return NotebookMilestone(
            code=self.code,
            label=self.label,
            unit=self.unit,
            threshold=self.threshold,
            weight=self.weight,
            quantity=self.quantity,
            cost=self.cost,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_notebook_milestone(code: str, label: str) -> NotebookMilestone:
    """Starts a notebook milestone in status idle."""
    return NotebookMilestone(
        code=code,
        label=label,
        unit="",
        threshold=0.0,
        weight=0.0,
        quantity=0,
        cost=0.0,
        channel="",
        status=NotebookMilestoneStatus.IDLE,
    )


class NotebookMilestoneRule(Protocol):
    """A rule a notebook milestone must pass. Check returns its problems, or none."""

    def check(self, item: NotebookMilestone) -> list[str]: ...


@dataclass
class NotebookMilestoneCostRangeRule:
    min: float
    max: float

    def check(self, item: NotebookMilestone) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class NotebookMilestoneRequiredCodeRule:
    message: str

    def check(self, item: NotebookMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: NotebookMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookMilestoneRequiredLabelRule:
    message: str

    def check(self, item: NotebookMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookMilestoneAllowedChannelRule:
    allowed: list[str]

    def check(self, item: NotebookMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is stale"]
        return []


@dataclass
class NotebookMilestoneRequiredChannelRule:
    message: str

    def check(self, item: NotebookMilestone) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookMilestoneValidator:
    """Runs every rule of a notebook milestone."""

    rules: list[NotebookMilestoneRule]

    def validate(self, item: NotebookMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_milestone_validator() -> NotebookMilestoneValidator:
    return NotebookMilestoneValidator(
        rules=[NotebookMilestoneCostRangeRule(min=2.8, max=3687.5), NotebookMilestoneRequiredCodeRule(message="notebook milestone needs a value"), NotebookMilestoneCodePrefixRule(prefix="OPS"), NotebookMilestoneRequiredLabelRule(message="notebook milestone needs a value"), NotebookMilestoneAllowedChannelRule(allowed=["lenient", "scheduled"]), NotebookMilestoneRequiredChannelRule(message="notebook milestone needs a value")],
    )


class NotebookMilestoneStore(Protocol):
    """Keeps notebook milestones by code."""

    def find(self, code: str) -> NotebookMilestone | None: ...

    def save(self, item: NotebookMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookMilestone]: ...


@dataclass
class MemoryNotebookMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookMilestone]
    order: list[str]

    def find(self, code: str) -> NotebookMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookMilestone) -> None:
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

    def list(self) -> list[NotebookMilestone]:
        out: list[NotebookMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_milestone_store() -> NotebookMilestoneStore:
    return MemoryNotebookMilestoneStore(items={}, order=[])


@dataclass
class CachedNotebookMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookMilestoneStore
    entries: dict[str, NotebookMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookMilestone]:
        return self.inner.list()


def new_cached_notebook_milestone_store(
    inner: MemoryNotebookMilestoneStore,
    ttl: int,
    clock: Clock,
) -> NotebookMilestoneStore:
    return CachedNotebookMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookMilestoneQuery:
    """Selects notebook milestones. Empty fields match all."""

    unit: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookMilestone) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookMilestone]) -> list[NotebookMilestone]:
        matched: list[NotebookMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_milestones(
    store: NotebookMilestoneStore,
    query: NotebookMilestoneQuery,
) -> list[NotebookMilestone]:
    return query.apply(store.list())


@dataclass
class NotebookMilestoneView:
    """How screens and exports show a notebook milestone."""

    code: str
    label_text: str
    unit: str
    threshold_text: str
    weight: str
    quantity: str
    cost: str
    channel_text: str
    status_label: str


def to_notebook_milestone_view(item: NotebookMilestone) -> NotebookMilestoneView:
    return NotebookMilestoneView(
        code=item.code,
        label_text=item.label,
        unit=truncate(item.unit, 80),
        threshold_text=format(item.threshold, ".2f"),
        weight=format(item.weight, ".2f"),
        quantity=str(item.quantity),
        cost=format(item.cost, ".2f"),
        channel_text=truncate(item.channel, 120),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_milestone_views(items: list[NotebookMilestone]) -> list[NotebookMilestoneView]:
    views: list[NotebookMilestoneView] = []
    for item in items:
        views.append(to_notebook_milestone_view(item))
    return views


def sum_notebook_milestone_view(view: NotebookMilestoneView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_weight = float(view.weight)
    parsed_quantity = int(view.quantity)
    return parsed_threshold + parsed_weight + float(parsed_quantity)


@dataclass
class NotebookMilestoneReport:
    """Totals of notebook milestones by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_notebook_milestone_report(
    title: str,
    items: list[NotebookMilestone],
    clock: Clock,
) -> NotebookMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return NotebookMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookMilestoneDesk:
    """Moves notebook milestones through their life cycle and keeps a journal of what it did."""

    store: NotebookMilestoneStore
    validator: NotebookMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_notebook_milestone_desk(store: NotebookMilestoneStore, clock: Clock) -> NotebookMilestoneDesk:
    return NotebookMilestoneDesk(
        store=store,
        validator=default_notebook_milestone_validator(),
        clock=clock,
        journal=[],
    )


def probe_notebook_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_notebook_milestone(score: float) -> str:
    """Names the band a notebook milestone score falls in."""
    if score < 5.7:
        return "elevated"
    if score < 55.0:
        return "watch"
    return "ok"
