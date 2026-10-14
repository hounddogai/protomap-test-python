"""Regional analysis plans: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalAnalysisPlanStatus(StrEnum):
    """Where a regional analysis plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalAnalysisPlan:
    """One regional analysis plan, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    starts_at: int
    null_ratio: float
    revision: int
    budget: float
    limit: int
    source: str
    segment: str
    status: RegionalAnalysisPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalAnalysisPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalAnalysisPlanStatus) -> bool:
        match self.status:
            case RegionalAnalysisPlanStatus.NEW:
                match next_:
                    case RegionalAnalysisPlanStatus.QUEUED:
                        return True
                return False
            case RegionalAnalysisPlanStatus.QUEUED:
                return next_ == RegionalAnalysisPlanStatus.RUNNING or next_ == RegionalAnalysisPlanStatus.DONE
            case RegionalAnalysisPlanStatus.RUNNING:
                return next_ == RegionalAnalysisPlanStatus.DONE or next_ == RegionalAnalysisPlanStatus.FAILED
            case RegionalAnalysisPlanStatus.DONE:
                return next_ == RegionalAnalysisPlanStatus.FAILED
        return False

    def move_to(self, next_: RegionalAnalysisPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional analysis plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(float(self.revision) - float(self.starts_at), 2)

    def copy(self) -> RegionalAnalysisPlan:
        return RegionalAnalysisPlan(
            code=self.code,
            title=self.title,
            description=self.description,
            starts_at=self.starts_at,
            null_ratio=self.null_ratio,
            revision=self.revision,
            budget=self.budget,
            limit=self.limit,
            source=self.source,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_analysis_plan(code: str, title: str) -> RegionalAnalysisPlan:
    """Starts a regional analysis plan in status new."""
    return RegionalAnalysisPlan(
        code=code,
        title=title,
        description="",
        starts_at=0,
        null_ratio=0.0,
        revision=0,
        budget=0.0,
        limit=0,
        source="",
        segment="",
        status=RegionalAnalysisPlanStatus.NEW,
    )


class RegionalAnalysisPlanRule(Protocol):
    """A rule a regional analysis plan must pass. Check returns its problems, or none."""

    def check(self, item: RegionalAnalysisPlan) -> list[str]: ...


@dataclass
class RegionalAnalysisPlanDescriptionLengthRule:
    max_length: int

    def check(self, item: RegionalAnalysisPlan) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalAnalysisPlanRequiredSourceRule:
    message: str

    def check(self, item: RegionalAnalysisPlan) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalAnalysisPlanStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalAnalysisPlan) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class RegionalAnalysisPlanValidator:
    """Runs every rule of a regional analysis plan."""

    rules: list[RegionalAnalysisPlanRule]

    def validate(self, item: RegionalAnalysisPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalAnalysisPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalAnalysisPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_analysis_plan_validator() -> RegionalAnalysisPlanValidator:
    return RegionalAnalysisPlanValidator(
        rules=[RegionalAnalysisPlanDescriptionLengthRule(max_length=255), RegionalAnalysisPlanRequiredSourceRule(message="regional analysis plan needs a value"), RegionalAnalysisPlanStartsAtRangeRule(min=1000, max=3600)],
    )


class RegionalAnalysisPlanStore(Protocol):
    """Keeps regional analysis plans by code."""

    def find(self, code: str) -> RegionalAnalysisPlan | None: ...

    def save(self, item: RegionalAnalysisPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalAnalysisPlan]: ...


@dataclass
class MemoryRegionalAnalysisPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalAnalysisPlan]
    order: list[str]

    def find(self, code: str) -> RegionalAnalysisPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalAnalysisPlan) -> None:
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

    def list(self) -> list[RegionalAnalysisPlan]:
        out: list[RegionalAnalysisPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_analysis_plan_store() -> RegionalAnalysisPlanStore:
    return MemoryRegionalAnalysisPlanStore(items={}, order=[])


@dataclass
class CachedRegionalAnalysisPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalAnalysisPlanStore
    entries: dict[str, RegionalAnalysisPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalAnalysisPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalAnalysisPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalAnalysisPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalAnalysisPlan]:
        return self.inner.list()


def new_cached_regional_analysis_plan_store(
    inner: MemoryRegionalAnalysisPlanStore,
    ttl: int,
    clock: Clock,
) -> RegionalAnalysisPlanStore:
    return CachedRegionalAnalysisPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalAnalysisPlanQuery:
    """Selects regional analysis plans. Empty fields match all."""

    source: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalAnalysisPlan) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalAnalysisPlan]) -> list[RegionalAnalysisPlan]:
        matched: list[RegionalAnalysisPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_analysis_plans(
    store: RegionalAnalysisPlanStore,
    query: RegionalAnalysisPlanQuery,
) -> list[RegionalAnalysisPlan]:
    return query.apply(store.list())


@dataclass
class RegionalAnalysisPlanView:
    """How screens and exports show a regional analysis plan."""

    code: str
    title_text: str
    description_text: str
    starts_at_text: str
    null_ratio: str
    revision: str
    budget_text: str
    limit_text: str
    source: str
    segment_text: str
    status_label: str


def to_regional_analysis_plan_view(item: RegionalAnalysisPlan) -> RegionalAnalysisPlanView:
    return RegionalAnalysisPlanView(
        code=item.code,
        title_text=item.title,
        description_text=item.description,
        starts_at_text=str(item.starts_at),
        null_ratio=format(item.null_ratio, ".2f"),
        revision=str(item.revision),
        budget_text=format(item.budget, ".2f"),
        limit_text=str(item.limit),
        source=truncate(item.source, 80),
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_regional_analysis_plan_views(items: list[RegionalAnalysisPlan]) -> list[RegionalAnalysisPlanView]:
    views: list[RegionalAnalysisPlanView] = []
    for item in items:
        views.append(to_regional_analysis_plan_view(item))
    return views


def sum_regional_analysis_plan_view(view: RegionalAnalysisPlanView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_null_ratio = float(view.null_ratio)
    parsed_revision = int(view.revision)
    return float(parsed_starts_at) + parsed_null_ratio + float(parsed_revision)


@dataclass
class RegionalAnalysisPlanReport:
    """Totals of regional analysis plans by source."""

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


def build_regional_analysis_plan_report(
    title: str,
    items: list[RegionalAnalysisPlan],
    clock: Clock,
) -> RegionalAnalysisPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalAnalysisPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalAnalysisPlanManager:
    """Moves regional analysis plans through their life cycle and keeps a journal of what it did."""

    store: RegionalAnalysisPlanStore
    validator: RegionalAnalysisPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional analysis plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalAnalysisPlanStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional analysis plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalAnalysisPlanStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_regional_analysis_plan_manager(
    store: RegionalAnalysisPlanStore,
    clock: Clock,
) -> RegionalAnalysisPlanManager:
    return RegionalAnalysisPlanManager(
        store=store,
        validator=default_regional_analysis_plan_validator(),
        clock=clock,
        journal=[],
    )


def regional_analysis_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_analysis_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
