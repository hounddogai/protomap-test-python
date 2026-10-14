"""Lenient masking rule windows: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientMaskingRuleWindowStatus(StrEnum):
    """Where a lenient masking rule window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientMaskingRuleWindow:
    """One lenient masking rule window, with what the planners need to act on it."""

    code: str
    label: str
    cost: float
    tags: list[str]
    dataset_id: str
    ratio: float
    attempts: int
    title: str
    partition: str
    window_days: int
    grace_days: int
    status: LenientMaskingRuleWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMaskingRuleWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientMaskingRuleWindowStatus) -> bool:
        match self.status:
            case LenientMaskingRuleWindowStatus.DRAFT:
                match next_:
                    case LenientMaskingRuleWindowStatus.ACTIVE:
                        return True
                return False
            case LenientMaskingRuleWindowStatus.PENDING:
                return next_ == LenientMaskingRuleWindowStatus.SUSPENDED
            case LenientMaskingRuleWindowStatus.ACTIVE:
                match next_:
                    case LenientMaskingRuleWindowStatus.SUSPENDED:
                        return True
                return False
            case LenientMaskingRuleWindowStatus.SUSPENDED:
                return next_ == LenientMaskingRuleWindowStatus.CLOSED
        return False

    def move_to(self, next_: LenientMaskingRuleWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient masking rule window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(self.cost + float(self.attempts), 2)

    def copy(self) -> LenientMaskingRuleWindow:
        return LenientMaskingRuleWindow(
            code=self.code,
            label=self.label,
            cost=self.cost,
            tags=self.tags,
            dataset_id=self.dataset_id,
            ratio=self.ratio,
            attempts=self.attempts,
            title=self.title,
            partition=self.partition,
            window_days=self.window_days,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_masking_rule_window(code: str, label: str) -> LenientMaskingRuleWindow:
    """Starts a lenient masking rule window in status draft."""
    return LenientMaskingRuleWindow(
        code=code,
        label=label,
        cost=0.0,
        tags=[],
        dataset_id="",
        ratio=0.0,
        attempts=0,
        title="",
        partition="",
        window_days=0,
        grace_days=0,
        status=LenientMaskingRuleWindowStatus.DRAFT,
    )


class LenientMaskingRuleWindowRule(Protocol):
    """A rule a lenient masking rule window must pass. Check returns its problems, or none."""

    def check(self, item: LenientMaskingRuleWindow) -> list[str]: ...


@dataclass
class LenientMaskingRuleWindowRequiredLabelRule:
    message: str

    def check(self, item: LenientMaskingRuleWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMaskingRuleWindowLabelLengthRule:
    max_length: int

    def check(self, item: LenientMaskingRuleWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMaskingRuleWindowWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LenientMaskingRuleWindow) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientMaskingRuleWindowValidator:
    """Runs every rule of a lenient masking rule window."""

    rules: list[LenientMaskingRuleWindowRule]

    def validate(self, item: LenientMaskingRuleWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientMaskingRuleWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMaskingRuleWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_masking_rule_window_validator() -> LenientMaskingRuleWindowValidator:
    return LenientMaskingRuleWindowValidator(
        rules=[LenientMaskingRuleWindowRequiredLabelRule(message="lenient masking rule window needs a value"), LenientMaskingRuleWindowLabelLengthRule(max_length=64), LenientMaskingRuleWindowWindowDaysRangeRule(min=16, max=86400)],
    )


class LenientMaskingRuleWindowStore(Protocol):
    """Keeps lenient masking rule windows by code."""

    def find(self, code: str) -> LenientMaskingRuleWindow | None: ...

    def save(self, item: LenientMaskingRuleWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMaskingRuleWindow]: ...


@dataclass
class MemoryLenientMaskingRuleWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMaskingRuleWindow]
    order: list[str]

    def find(self, code: str) -> LenientMaskingRuleWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMaskingRuleWindow) -> None:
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

    def list(self) -> list[LenientMaskingRuleWindow]:
        out: list[LenientMaskingRuleWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_masking_rule_window_store() -> LenientMaskingRuleWindowStore:
    return MemoryLenientMaskingRuleWindowStore(items={}, order=[])


@dataclass
class CachedLenientMaskingRuleWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMaskingRuleWindowStore
    entries: dict[str, LenientMaskingRuleWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMaskingRuleWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMaskingRuleWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMaskingRuleWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMaskingRuleWindow]:
        return self.inner.list()


def new_cached_lenient_masking_rule_window_store(
    inner: MemoryLenientMaskingRuleWindowStore,
    ttl: int,
    clock: Clock,
) -> LenientMaskingRuleWindowStore:
    return CachedLenientMaskingRuleWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMaskingRuleWindowQuery:
    """Selects lenient masking rule windows. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMaskingRuleWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMaskingRuleWindow]) -> list[LenientMaskingRuleWindow]:
        matched: list[LenientMaskingRuleWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_masking_rule_windows(
    store: LenientMaskingRuleWindowStore,
    query: LenientMaskingRuleWindowQuery,
) -> list[LenientMaskingRuleWindow]:
    return query.apply(store.list())


@dataclass
class LenientMaskingRuleWindowView:
    """How screens and exports show a lenient masking rule window."""

    code: str
    label_text: str
    cost: str
    dataset_id: str
    ratio_text: str
    attempts: str
    title: str
    partition: str
    window_days: str
    grace_days: str
    status_label: str


def to_lenient_masking_rule_window_view(item: LenientMaskingRuleWindow) -> LenientMaskingRuleWindowView:
    return LenientMaskingRuleWindowView(
        code=item.code,
        label_text=truncate(item.label, 64),
        cost=format(item.cost, ".2f"),
        dataset_id=item.dataset_id,
        ratio_text=format(item.ratio, ".2f"),
        attempts=str(item.attempts),
        title=item.title,
        partition=item.partition,
        window_days=str(item.window_days),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_masking_rule_window_views(
    items: list[LenientMaskingRuleWindow],
) -> list[LenientMaskingRuleWindowView]:
    views: list[LenientMaskingRuleWindowView] = []
    for item in items:
        views.append(to_lenient_masking_rule_window_view(item))
    return views


def sum_lenient_masking_rule_window_view(view: LenientMaskingRuleWindowView) -> float:
    parsed_cost = float(view.cost)
    parsed_ratio = float(view.ratio_text)
    parsed_attempts = int(view.attempts)
    return parsed_cost + parsed_ratio + float(parsed_attempts)


@dataclass
class LenientMaskingRuleWindowReport:
    """Totals of lenient masking rule windows by label."""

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


def build_lenient_masking_rule_window_report(
    title: str,
    items: list[LenientMaskingRuleWindow],
    clock: Clock,
) -> LenientMaskingRuleWindowReport:
    groups: dict[str, list[LenientMaskingRuleWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientMaskingRuleWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return LenientMaskingRuleWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientMaskingRuleWindowWorkflow:
    """Moves lenient masking rule windows through their life cycle and keeps a journal of what it did."""

    store: LenientMaskingRuleWindowStore
    validator: LenientMaskingRuleWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient masking rule window {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientMaskingRuleWindowStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient masking rule window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientMaskingRuleWindowStatus.CLOSED)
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


def new_lenient_masking_rule_window_workflow(
    store: LenientMaskingRuleWindowStore,
    clock: Clock,
) -> LenientMaskingRuleWindowWorkflow:
    return LenientMaskingRuleWindowWorkflow(
        store=store,
        validator=default_lenient_masking_rule_window_validator(),
        clock=clock,
        journal=[],
    )


def probe_lenient_masking_rule_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-masking-rule-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_masking_rule_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
