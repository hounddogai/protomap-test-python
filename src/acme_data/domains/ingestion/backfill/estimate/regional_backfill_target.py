"""Regional backfill targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalBackfillTargetStatus(StrEnum):
    """Where a regional backfill target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalBackfillTarget:
    """The record of a regional backfill target and its current status."""

    code: str
    name: str
    reviewer: str
    category: str
    row_count: int
    margin: float
    status: RegionalBackfillTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBackfillTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalBackfillTargetStatus) -> bool:
        match self.status:
            case RegionalBackfillTargetStatus.NEW:
                return next_ == RegionalBackfillTargetStatus.DONE
            case RegionalBackfillTargetStatus.QUEUED:
                match next_:
                    case RegionalBackfillTargetStatus.RUNNING | RegionalBackfillTargetStatus.FAILED:
                        return True
                return False
            case RegionalBackfillTargetStatus.RUNNING:
                return next_ == RegionalBackfillTargetStatus.DONE or next_ == RegionalBackfillTargetStatus.FAILED
            case RegionalBackfillTargetStatus.DONE:
                match next_:
                    case RegionalBackfillTargetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalBackfillTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional backfill target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional backfill target'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.row_count) * self.margin, 2)

    def copy(self) -> RegionalBackfillTarget:
        return RegionalBackfillTarget(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            category=self.category,
            row_count=self.row_count,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_regional_backfill_target(code: str, name: str) -> RegionalBackfillTarget:
    """Starts a regional backfill target in status new."""
    return RegionalBackfillTarget(
        code=code,
        name=name,
        reviewer="",
        category="",
        row_count=0,
        margin=0.0,
        status=RegionalBackfillTargetStatus.NEW,
    )


class RegionalBackfillTargetRule(Protocol):
    """A rule a regional backfill target must pass. Check returns its problems, or none."""

    def check(self, item: RegionalBackfillTarget) -> list[str]: ...


@dataclass
class RegionalBackfillTargetRowCountRangeRule:
    min: int
    max: int

    def check(self, item: RegionalBackfillTarget) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class RegionalBackfillTargetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalBackfillTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class RegionalBackfillTargetRequiredCategoryRule:
    message: str

    def check(self, item: RegionalBackfillTarget) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBackfillTargetNameLengthRule:
    max_length: int

    def check(self, item: RegionalBackfillTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBackfillTargetRequiredReviewerRule:
    message: str

    def check(self, item: RegionalBackfillTarget) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBackfillTargetValidator:
    """Runs every rule of a regional backfill target."""

    rules: list[RegionalBackfillTargetRule]

    def validate(self, item: RegionalBackfillTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalBackfillTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalBackfillTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_backfill_target_validator() -> RegionalBackfillTargetValidator:
    return RegionalBackfillTargetValidator(
        rules=[RegionalBackfillTargetRowCountRangeRule(min=16, max=255), RegionalBackfillTargetAllowedCodeRule(allowed=["lenient"]), RegionalBackfillTargetRequiredCategoryRule(message="regional backfill target needs a value"), RegionalBackfillTargetNameLengthRule(max_length=3600), RegionalBackfillTargetRequiredReviewerRule(message="regional backfill target needs an entry")],
    )


class RegionalBackfillTargetStore(Protocol):
    """Keeps regional backfill targets by code."""

    def find(self, code: str) -> RegionalBackfillTarget | None: ...

    def save(self, item: RegionalBackfillTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBackfillTarget]: ...


@dataclass
class MemoryRegionalBackfillTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBackfillTarget]
    order: list[str]

    def find(self, code: str) -> RegionalBackfillTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBackfillTarget) -> None:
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

    def list(self) -> list[RegionalBackfillTarget]:
        out: list[RegionalBackfillTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_backfill_target_store() -> RegionalBackfillTargetStore:
    return MemoryRegionalBackfillTargetStore(items={}, order=[])


@dataclass
class CachedRegionalBackfillTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBackfillTargetStore
    entries: dict[str, RegionalBackfillTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBackfillTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBackfillTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBackfillTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBackfillTarget]:
        return self.inner.list()


def new_cached_regional_backfill_target_store(
    inner: MemoryRegionalBackfillTargetStore,
    ttl: int,
    clock: Clock,
) -> RegionalBackfillTargetStore:
    return CachedRegionalBackfillTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBackfillTargetQuery:
    """Selects regional backfill targets. Empty fields match all."""

    category: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBackfillTarget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBackfillTarget]) -> list[RegionalBackfillTarget]:
        matched: list[RegionalBackfillTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_backfill_targets(
    store: RegionalBackfillTargetStore,
    query: RegionalBackfillTargetQuery,
) -> list[RegionalBackfillTarget]:
    return query.apply(store.list())


@dataclass
class RegionalBackfillTargetView:
    """How screens and exports show a regional backfill target."""

    code: str
    name: str
    reviewer_text: str
    category: str
    row_count_text: str
    margin: str
    status_label: str


def to_regional_backfill_target_view(item: RegionalBackfillTarget) -> RegionalBackfillTargetView:
    return RegionalBackfillTargetView(
        code=truncate(item.code, 80),
        name=item.name,
        reviewer_text=item.reviewer,
        category=truncate(item.category, 40),
        row_count_text=str(item.row_count),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_backfill_target_views(items: list[RegionalBackfillTarget]) -> list[RegionalBackfillTargetView]:
    views: list[RegionalBackfillTargetView] = []
    for item in items:
        views.append(to_regional_backfill_target_view(item))
    return views


def sum_regional_backfill_target_view(view: RegionalBackfillTargetView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_margin = float(view.margin)
    return float(parsed_row_count) + parsed_margin


@dataclass
class RegionalBackfillTargetReport:
    """Totals of regional backfill targets by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_regional_backfill_target_report(
    title: str,
    items: list[RegionalBackfillTarget],
    clock: Clock,
) -> RegionalBackfillTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalBackfillTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalBackfillTargetWorkflow:
    """Moves regional backfill targets through their life cycle and keeps a journal of what it did."""

    store: RegionalBackfillTargetStore
    validator: RegionalBackfillTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill target {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalBackfillTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional backfill target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalBackfillTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_regional_backfill_target_workflow(
    store: RegionalBackfillTargetStore,
    clock: Clock,
) -> RegionalBackfillTargetWorkflow:
    return RegionalBackfillTargetWorkflow(
        store=store,
        validator=default_regional_backfill_target_validator(),
        clock=clock,
        journal=[],
    )


def regional_backfill_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_backfill_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28433.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28433.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_regional_backfill_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
