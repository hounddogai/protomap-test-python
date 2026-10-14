"""Snapshot windows: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotWindowStatus(StrEnum):
    """Where a snapshot window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SnapshotWindow:
    """One snapshot window, with what the planners need to act on it."""

    code: str
    title: str
    approved: bool
    feature_name: str
    tags: list[str]
    score: float
    status: SnapshotWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotWindowStatus) -> bool:
        match self.status:
            case SnapshotWindowStatus.CREATED:
                return next_ == SnapshotWindowStatus.PUBLISHED or next_ == SnapshotWindowStatus.RETIRED
            case SnapshotWindowStatus.VALIDATED:
                return next_ == SnapshotWindowStatus.RETIRED
            case SnapshotWindowStatus.PUBLISHED:
                return next_ == SnapshotWindowStatus.RETIRED
        return False

    def move_to(self, next_: SnapshotWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> SnapshotWindow:
        return SnapshotWindow(
            code=self.code,
            title=self.title,
            approved=self.approved,
            feature_name=self.feature_name,
            tags=self.tags,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_snapshot_window(code: str, title: str) -> SnapshotWindow:
    """Starts a snapshot window in status created."""
    return SnapshotWindow(
        code=code,
        title=title,
        approved=False,
        feature_name="",
        tags=[],
        score=0.0,
        status=SnapshotWindowStatus.CREATED,
    )


class SnapshotWindowRule(Protocol):
    """A rule a snapshot window must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotWindow) -> list[str]: ...


@dataclass
class SnapshotWindowTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: SnapshotWindow) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class SnapshotWindowTitleLengthRule:
    max_length: int

    def check(self, item: SnapshotWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotWindowScoreRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotWindow) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class SnapshotWindowValidator:
    """Runs every rule of a snapshot window."""

    rules: list[SnapshotWindowRule]

    def validate(self, item: SnapshotWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_window_validator() -> SnapshotWindowValidator:
    return SnapshotWindowValidator(
        rules=[SnapshotWindowTagsLimitRule(max_count=1000, banned=["pending", "pending"]), SnapshotWindowTitleLengthRule(max_length=80), SnapshotWindowScoreRangeRule(min=4.1, max=4053.8)],
    )


class SnapshotWindowStore(Protocol):
    """Keeps snapshot windows by code."""

    def find(self, code: str) -> SnapshotWindow | None: ...

    def save(self, item: SnapshotWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotWindow]: ...


@dataclass
class MemorySnapshotWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotWindow]
    order: list[str]

    def find(self, code: str) -> SnapshotWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotWindow) -> None:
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

    def list(self) -> list[SnapshotWindow]:
        out: list[SnapshotWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_window_store() -> SnapshotWindowStore:
    return MemorySnapshotWindowStore(items={}, order=[])


@dataclass
class CachedSnapshotWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotWindowStore
    entries: dict[str, SnapshotWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotWindow]:
        return self.inner.list()


def new_cached_snapshot_window_store(
    inner: MemorySnapshotWindowStore,
    ttl: int,
    clock: Clock,
) -> SnapshotWindowStore:
    return CachedSnapshotWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotWindowQuery:
    """Selects snapshot windows. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotWindow]) -> list[SnapshotWindow]:
        matched: list[SnapshotWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_windows(store: SnapshotWindowStore, query: SnapshotWindowQuery) -> list[SnapshotWindow]:
    return query.apply(store.list())


class SnapshotWindowModifier(Protocol):
    """One step of the snapshot window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotWindow, value: float) -> float: ...


@dataclass
class FlaggedSnapshotWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleSnapshotWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SnapshotWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSnapshotWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSnapshotWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSnapshotWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SnapshotWindowScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: SnapshotWindow, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class SnapshotWindowEngine:
    """Runs the snapshot window steps in order and keeps a trace of each."""

    steps: list[SnapshotWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SnapshotWindow) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_snapshot_window_engine(flags: Registry) -> SnapshotWindowEngine:
    return SnapshotWindowEngine(
        steps=[FlaggedSnapshotWindowAdjuster(flags=flags, flag="snapshot-window-tiered", percent=5.0), TitleSnapshotWindowAdjuster(factors={"central": 0.85, "east": 1.28, "west": 1.01}), CapSnapshotWindowAdjuster(cap=6928.0), MinimumSnapshotWindowAdjuster(minimum=10.3), RoundingSnapshotWindowAdjuster(step=0.1), SnapshotWindowScoreOffsetAdjuster(weight=0.79)],
        trace=[],
        floor=1.5,
        ceiling=22359.1,
    )


@dataclass
class SnapshotWindowView:
    """How screens and exports show a snapshot window."""

    code: str
    title: str
    approved: str
    feature_name: str
    score: str
    status_label: str


def to_snapshot_window_view(item: SnapshotWindow) -> SnapshotWindowView:
    return SnapshotWindowView(
        code=item.code,
        title=item.title,
        approved=f"{item.approved}",
        feature_name=item.feature_name,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_window_views(items: list[SnapshotWindow]) -> list[SnapshotWindowView]:
    views: list[SnapshotWindowView] = []
    for item in items:
        views.append(to_snapshot_window_view(item))
    return views


def sum_snapshot_window_view(view: SnapshotWindowView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class SnapshotWindowReport:
    """Totals of snapshot windows by title."""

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


def build_snapshot_window_report(title: str, items: list[SnapshotWindow], clock: Clock) -> SnapshotWindowReport:
    groups: dict[str, list[SnapshotWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SnapshotWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotWindowCoordinator:
    """Moves snapshot windows through their life cycle and keeps a journal of what it did."""

    store: SnapshotWindowStore
    validator: SnapshotWindowValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot window {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_snapshot_window_coordinator(
    store: SnapshotWindowStore,
    clock: Clock,
    flags: Registry,
) -> SnapshotWindowCoordinator:
    return SnapshotWindowCoordinator(
        store=store,
        validator=default_snapshot_window_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_window_engine(flags),
    )


def snapshot_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4219.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4219.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_snapshot_window_code(code: str) -> str:
    """Puts a snapshot window code in its canonical SW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SW-"):
        return clean
    return f"SW-{clean.replace(' ', '-')}"
