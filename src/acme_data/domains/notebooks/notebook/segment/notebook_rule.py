"""Notebook rules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class NotebookRuleStatus(StrEnum):
    """Where a notebook rule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class NotebookRule:
    """A notebook rule. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    job_id: str
    starts_at: int
    retries: int
    source: str
    status: NotebookRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookRuleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: NotebookRuleStatus) -> bool:
        match self.status:
            case NotebookRuleStatus.IDLE:
                match next_:
                    case NotebookRuleStatus.READY | NotebookRuleStatus.DRAINING:
                        return True
                return False
            case NotebookRuleStatus.WARMING:
                match next_:
                    case NotebookRuleStatus.READY | NotebookRuleStatus.DRAINING:
                        return True
                return False
            case NotebookRuleStatus.READY:
                return next_ == NotebookRuleStatus.STOPPED
            case NotebookRuleStatus.DRAINING:
                return next_ == NotebookRuleStatus.STOPPED
        return False

    def move_to(self, next_: NotebookRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'notebook rule'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.retries) * float(self.starts_at), 2)

    def copy(self) -> NotebookRule:
        return NotebookRule(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            job_id=self.job_id,
            starts_at=self.starts_at,
            retries=self.retries,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_notebook_rule(code: str, title: str) -> NotebookRule:
    """Starts a notebook rule in status idle."""
    return NotebookRule(
        code=code,
        title=title,
        maximum=0.0,
        job_id="",
        starts_at=0,
        retries=0,
        source="",
        status=NotebookRuleStatus.IDLE,
    )


class NotebookRuleRule(Protocol):
    """A rule a notebook rule must pass. Check returns its problems, or none."""

    def check(self, item: NotebookRule) -> list[str]: ...


@dataclass
class NotebookRuleJobIdLengthRule:
    max_length: int

    def check(self, item: NotebookRule) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookRuleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: NotebookRule) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class NotebookRuleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class NotebookRuleRequiredCodeRule:
    message: str

    def check(self, item: NotebookRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookRuleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: NotebookRule) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookRuleRequiredJobIdRule:
    message: str

    def check(self, item: NotebookRule) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookRuleValidator:
    """Runs every rule of a notebook rule."""

    rules: list[NotebookRuleRule]

    def validate(self, item: NotebookRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_rule_validator() -> NotebookRuleValidator:
    return NotebookRuleValidator(
        rules=[NotebookRuleJobIdLengthRule(max_length=32), NotebookRuleRetriesRangeRule(min=16, max=86400), NotebookRuleAllowedCodeRule(allowed=[]), NotebookRuleRequiredCodeRule(message="notebook rule needs an entry"), NotebookRuleStartsAtRangeRule(min=1000, max=3600), NotebookRuleRequiredJobIdRule(message="notebook rule needs this field")],
    )


class NotebookRuleStore(Protocol):
    """Keeps notebook rules by code."""

    def find(self, code: str) -> NotebookRule | None: ...

    def save(self, item: NotebookRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookRule]: ...


@dataclass
class MemoryNotebookRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookRule]
    order: list[str]

    def find(self, code: str) -> NotebookRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookRule) -> None:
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

    def list(self) -> list[NotebookRule]:
        out: list[NotebookRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_rule_store() -> NotebookRuleStore:
    return MemoryNotebookRuleStore(items={}, order=[])


@dataclass
class CachedNotebookRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookRuleStore
    entries: dict[str, NotebookRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookRule]:
        return self.inner.list()


def new_cached_notebook_rule_store(inner: MemoryNotebookRuleStore, ttl: int, clock: Clock) -> NotebookRuleStore:
    return CachedNotebookRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookRuleQuery:
    """Selects notebook rules. Empty fields match all."""

    source: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookRule]) -> list[NotebookRule]:
        matched: list[NotebookRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_rules(store: NotebookRuleStore, query: NotebookRuleQuery) -> list[NotebookRule]:
    return query.apply(store.list())


@dataclass
class NotebookRuleView:
    """How screens and exports show a notebook rule."""

    code: str
    title: str
    maximum: str
    job_id: str
    starts_at: str
    retries: str
    source: str
    status_label: str


def to_notebook_rule_view(item: NotebookRule) -> NotebookRuleView:
    return NotebookRuleView(
        code=item.code,
        title=truncate(item.title, 40),
        maximum=format(item.maximum, ".2f"),
        job_id=item.job_id,
        starts_at=str(item.starts_at),
        retries=str(item.retries),
        source=truncate(item.source, 80),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_rule_views(items: list[NotebookRule]) -> list[NotebookRuleView]:
    views: list[NotebookRuleView] = []
    for item in items:
        views.append(to_notebook_rule_view(item))
    return views


def sum_notebook_rule_view(view: NotebookRuleView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_starts_at = int(view.starts_at)
    parsed_retries = int(view.retries)
    return parsed_maximum + float(parsed_starts_at) + float(parsed_retries)


@dataclass
class NotebookRuleReport:
    """Totals of notebook rules by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_notebook_rule_report(title: str, items: list[NotebookRule], clock: Clock) -> NotebookRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return NotebookRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookRuleDesk:
    """Moves notebook rules through their life cycle and keeps a journal of what it did."""

    store: NotebookRuleStore
    validator: NotebookRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookRuleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookRuleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_notebook_rule_desk(store: NotebookRuleStore, clock: Clock) -> NotebookRuleDesk:
    return NotebookRuleDesk(store=store, validator=default_notebook_rule_validator(), clock=clock, journal=[])


def notebook_rule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_notebook_rule(score: float) -> str:
    """Names the band a notebook rule score falls in."""
    if score < 3.9:
        return "medium"
    if score < 23.2:
        return "ok"
    if score < 28.5:
        return "watch"
    if score < 81.2:
        return "high"
    return "elevated"


def notebook_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64520.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64520.0:
            break
        spent += amount
        accepted += 1
    return accepted
