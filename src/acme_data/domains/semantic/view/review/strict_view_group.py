"""Strict view groups: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.view_checkpoint.pending_view_checkpoint import pending_view_checkpoint_weight
from acme_data.domains.semantic.view.view_checkpoint.view_mapping import ViewMapping
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictViewGroupStatus(StrEnum):
    """Where a strict view group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StrictViewGroup:
    """A strict view group as the view team keeps it."""

    code: str
    title: str
    owner_id: str
    visible: bool
    starts_at: int
    tags: list[str]
    status: StrictViewGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictViewGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StrictViewGroupStatus) -> bool:
        match self.status:
            case StrictViewGroupStatus.NEW:
                match next_:
                    case StrictViewGroupStatus.RUNNING | StrictViewGroupStatus.FAILED:
                        return True
                return False
            case StrictViewGroupStatus.QUEUED:
                return next_ == StrictViewGroupStatus.RUNNING or next_ == StrictViewGroupStatus.DONE
            case StrictViewGroupStatus.RUNNING:
                match next_:
                    case StrictViewGroupStatus.DONE:
                        return True
                return False
            case StrictViewGroupStatus.DONE:
                return next_ == StrictViewGroupStatus.FAILED
        return False

    def move_to(self, next_: StrictViewGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict view group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> StrictViewGroup:
        return StrictViewGroup(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            visible=self.visible,
            starts_at=self.starts_at,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_view_group(code: str, title: str) -> StrictViewGroup:
    """Starts a strict view group in status new."""
    return StrictViewGroup(
        code=code,
        title=title,
        owner_id="",
        visible=False,
        starts_at=0,
        tags=[],
        status=StrictViewGroupStatus.NEW,
    )


class StrictViewGroupRule(Protocol):
    """A rule a strict view group must pass. Check returns its problems, or none."""

    def check(self, item: StrictViewGroup) -> list[str]: ...


@dataclass
class StrictViewGroupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictViewGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class StrictViewGroupVisibleGuardRule:
    limit: int

    def check(self, item: StrictViewGroup) -> list[str]:
        if item.visible and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class StrictViewGroupStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictViewGroup) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictViewGroupOwnerIdLengthRule:
    max_length: int

    def check(self, item: StrictViewGroup) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictViewGroupValidator:
    """Runs every rule of a strict view group."""

    rules: list[StrictViewGroupRule]

    def validate(self, item: StrictViewGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictViewGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictViewGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_view_group_validator() -> StrictViewGroupValidator:
    return StrictViewGroupValidator(
        rules=[StrictViewGroupAllowedCodeRule(allowed=["pending"]), StrictViewGroupVisibleGuardRule(limit=80), StrictViewGroupStartsAtRangeRule(min=80, max=1000), StrictViewGroupOwnerIdLengthRule(max_length=32)],
    )


class StrictViewGroupStore(Protocol):
    """Keeps strict view groups by code."""

    def find(self, code: str) -> StrictViewGroup | None: ...

    def save(self, item: StrictViewGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictViewGroup]: ...


@dataclass
class MemoryStrictViewGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictViewGroup]
    order: list[str]

    def find(self, code: str) -> StrictViewGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictViewGroup) -> None:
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

    def list(self) -> list[StrictViewGroup]:
        out: list[StrictViewGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_view_group_store() -> StrictViewGroupStore:
    return MemoryStrictViewGroupStore(items={}, order=[])


@dataclass
class CachedStrictViewGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictViewGroupStore
    entries: dict[str, StrictViewGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictViewGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictViewGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictViewGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictViewGroup]:
        return self.inner.list()


def new_cached_strict_view_group_store(
    inner: MemoryStrictViewGroupStore,
    ttl: int,
    clock: Clock,
) -> StrictViewGroupStore:
    return CachedStrictViewGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StrictViewGroupQuery:
    """Selects strict view groups. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictViewGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictViewGroup]) -> list[StrictViewGroup]:
        matched: list[StrictViewGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_view_groups(store: StrictViewGroupStore, query: StrictViewGroupQuery) -> list[StrictViewGroup]:
    return query.apply(store.list())


class StrictViewGroupFactor(Protocol):
    """One step of the strict view group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictViewGroup, value: float) -> float: ...


@dataclass
class CapStrictViewGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictViewGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStrictViewGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictViewGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStrictViewGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictViewGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleStrictViewGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictViewGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictViewGroupEngine:
    """Runs the strict view group steps in order and keeps a trace of each."""

    steps: list[StrictViewGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictViewGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictViewGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_view_group_engine(flags: Registry) -> StrictViewGroupEngine:
    return StrictViewGroupEngine(
        steps=[CapStrictViewGroupAdjuster(cap=11419.0), FlaggedStrictViewGroupAdjuster(flags=flags, flag="strict-view-group-pending", percent=-5.4), PercentStrictViewGroupAdjuster(percent=20.6), TitleStrictViewGroupAdjuster(factors={"west": 1.39, "central": 1.32, "north": 0.8})],
        trace=[],
        floor=2.9,
        ceiling=20690.9,
    )


@dataclass
class StrictViewGroupView:
    """How screens and exports show a strict view group."""

    code_text: str
    title_text: str
    owner_id: str
    visible: str
    starts_at: str
    status_label: str


def to_strict_view_group_view(item: StrictViewGroup) -> StrictViewGroupView:
    return StrictViewGroupView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        owner_id=item.owner_id,
        visible=f"{item.visible}",
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_strict_view_group_views(items: list[StrictViewGroup]) -> list[StrictViewGroupView]:
    views: list[StrictViewGroupView] = []
    for item in items:
        views.append(to_strict_view_group_view(item))
    return views


def sum_strict_view_group_view(view: StrictViewGroupView) -> float:
    parsed_starts_at = int(view.starts_at)
    return float(parsed_starts_at)


@dataclass
class StrictViewGroupReport:
    """Totals of strict view groups by title."""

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


def build_strict_view_group_report(title: str, items: list[StrictViewGroup], clock: Clock) -> StrictViewGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictViewGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictViewGroupWorkflow:
    """Moves strict view groups through their life cycle and keeps a journal of what it did."""

    store: StrictViewGroupStore
    validator: StrictViewGroupValidator
    clock: Clock
    journal: list[str]
    engine: StrictViewGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict view group {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictViewGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict view group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictViewGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict view group {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_strict_view_group_workflow(
    store: StrictViewGroupStore,
    clock: Clock,
    flags: Registry,
) -> StrictViewGroupWorkflow:
    return StrictViewGroupWorkflow(
        store=store,
        validator=default_strict_view_group_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_view_group_engine(flags),
    )


def merge_strict_view_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_view_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_strict_view_group(score: float) -> str:
    """Names the band a strict view group score falls in."""
    if score < 14.4:
        return "minimal"
    if score < 86.3:
        return "medium"
    return "ok"


def normalize_strict_view_group_code(code: str) -> str:
    """Puts a strict view group code in its canonical SVG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SVG-"):
        return clean
    return f"SVG-{clean.replace(' ', '-')}"


def summarize_view_mappings_for_group(items: list[ViewMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_strict_view_groups_from_mapping(items: list[ViewMapping]) -> list[StrictViewGroup]:
    out: list[StrictViewGroup] = []
    for item in items:
        derived = new_strict_view_group(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_strict_view_group(item: StrictViewGroup) -> float:
    return pending_view_checkpoint_weight(6, True)
