"""Notebook scores: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.window.legacy_snapshot_proposal import classify_legacy_snapshot_proposal
from acme_data.domains.notebooks.snapshot.window.snapshot_notice import SnapshotNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class NotebookScoreStatus(StrEnum):
    """Where a notebook score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class NotebookScore:
    """A notebook score as the notebook team keeps it."""

    code: str
    title: str
    window_days: int
    region: str
    minimum: float
    status: NotebookScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: NotebookScoreStatus) -> bool:
        match self.status:
            case NotebookScoreStatus.PLANNED:
                return next_ == NotebookScoreStatus.SCHEDULED
            case NotebookScoreStatus.SCHEDULED:
                return next_ == NotebookScoreStatus.COMPLETED
            case NotebookScoreStatus.IN_PROGRESS:
                return next_ == NotebookScoreStatus.COMPLETED or next_ == NotebookScoreStatus.CANCELLED
            case NotebookScoreStatus.COMPLETED:
                match next_:
                    case NotebookScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'notebook score'} {self.code}"

    def effective_load(self) -> float:
        return round(self.minimum - float(self.window_days), 2)

    def copy(self) -> NotebookScore:
        return NotebookScore(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            region=self.region,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_notebook_score(code: str, title: str) -> NotebookScore:
    """Starts a notebook score in status planned."""
    return NotebookScore(
        code=code,
        title=title,
        window_days=0,
        region="",
        minimum=0.0,
        status=NotebookScoreStatus.PLANNED,
    )


class NotebookScoreRule(Protocol):
    """A rule a notebook score must pass. Check returns its problems, or none."""

    def check(self, item: NotebookScore) -> list[str]: ...


@dataclass
class NotebookScoreRequiredRegionRule:
    message: str

    def check(self, item: NotebookScore) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookScoreCodeLengthRule:
    max_length: int

    def check(self, item: NotebookScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookScoreTitleLengthRule:
    max_length: int

    def check(self, item: NotebookScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookScoreRequiredTitleRule:
    message: str

    def check(self, item: NotebookScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookScoreWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: NotebookScore) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class NotebookScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class NotebookScoreValidator:
    """Runs every rule of a notebook score."""

    rules: list[NotebookScoreRule]

    def validate(self, item: NotebookScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_score_validator() -> NotebookScoreValidator:
    return NotebookScoreValidator(
        rules=[NotebookScoreRequiredRegionRule(message="notebook score needs an entry"), NotebookScoreCodeLengthRule(max_length=86400), NotebookScoreTitleLengthRule(max_length=1000), NotebookScoreRequiredTitleRule(message="notebook score needs a value"), NotebookScoreWindowDaysRangeRule(min=64, max=120), NotebookScoreAllowedCodeRule(allowed=["manual", "global"])],
    )


class NotebookScoreStore(Protocol):
    """Keeps notebook scores by code."""

    def find(self, code: str) -> NotebookScore | None: ...

    def save(self, item: NotebookScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookScore]: ...


@dataclass
class MemoryNotebookScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookScore]
    order: list[str]

    def find(self, code: str) -> NotebookScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookScore) -> None:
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

    def list(self) -> list[NotebookScore]:
        out: list[NotebookScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_score_store() -> NotebookScoreStore:
    return MemoryNotebookScoreStore(items={}, order=[])


@dataclass
class CachedNotebookScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookScoreStore
    entries: dict[str, NotebookScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookScore]:
        return self.inner.list()


def new_cached_notebook_score_store(inner: MemoryNotebookScoreStore, ttl: int, clock: Clock) -> NotebookScoreStore:
    return CachedNotebookScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookScoreQuery:
    """Selects notebook scores. Empty fields match all."""

    region: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookScore) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookScore]) -> list[NotebookScore]:
        matched: list[NotebookScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_scores(store: NotebookScoreStore, query: NotebookScoreQuery) -> list[NotebookScore]:
    return query.apply(store.list())


class NotebookScoreFactor(Protocol):
    """One step of the notebook score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookScore, value: float) -> float: ...


@dataclass
class MinimumNotebookScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedNotebookScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentNotebookScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingNotebookScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NotebookScoreWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: NotebookScore, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RegionNotebookScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: NotebookScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class NotebookScoreEngine:
    """Runs the notebook score steps in order and keeps a trace of each."""

    steps: list[NotebookScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: NotebookScore) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[NotebookScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_notebook_score_engine(flags: Registry) -> NotebookScoreEngine:
    return NotebookScoreEngine(
        steps=[MinimumNotebookScoreAdjuster(minimum=15.8), FlaggedNotebookScoreAdjuster(flags=flags, flag="notebook-score-fallback", percent=-8.4), PercentNotebookScoreAdjuster(percent=-18.3), RoundingNotebookScoreAdjuster(step=0.25), NotebookScoreWindowDaysOffsetAdjuster(weight=0.61), RegionNotebookScoreAdjuster(factors={"south": 0.75, "east": 1.16})],
        trace=[],
        floor=0.7,
        ceiling=54250.4,
    )


@dataclass
class NotebookScoreView:
    """How screens and exports show a notebook score."""

    code: str
    title: str
    window_days: str
    region: str
    minimum: str
    status_label: str


def to_notebook_score_view(item: NotebookScore) -> NotebookScoreView:
    return NotebookScoreView(
        code=truncate(item.code, 40),
        title=item.title,
        window_days=str(item.window_days),
        region=truncate(item.region, 64),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_score_views(items: list[NotebookScore]) -> list[NotebookScoreView]:
    views: list[NotebookScoreView] = []
    for item in items:
        views.append(to_notebook_score_view(item))
    return views


def sum_notebook_score_view(view: NotebookScoreView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_minimum = float(view.minimum)
    return float(parsed_window_days) + parsed_minimum


def notebook_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_notebook_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def notebook_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76050.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76050.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_snapshot_notices_for_score(items: list[SnapshotNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_notebook_scores_from_notice(items: list[SnapshotNotice]) -> list[NotebookScore]:
    out: list[NotebookScore] = []
    for item in items:
        derived = new_notebook_score(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_notebook_score(item: NotebookScore) -> str:
    return classify_legacy_snapshot_proposal(item.effective_load())
