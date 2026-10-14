"""Weighted metric scores: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedMetricScoreStatus(StrEnum):
    """Where a weighted metric score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedMetricScore:
    """A weighted metric score as the metric team keeps it."""

    code: str
    title: str
    visible: bool
    approved: bool
    archived: bool
    capacity: int
    reviewer: str
    floor_value: float
    owner_team: str
    priority: int
    status: WeightedMetricScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMetricScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedMetricScoreStatus) -> bool:
        match self.status:
            case WeightedMetricScoreStatus.IDLE:
                return next_ == WeightedMetricScoreStatus.READY or next_ == WeightedMetricScoreStatus.DRAINING
            case WeightedMetricScoreStatus.WARMING:
                match next_:
                    case WeightedMetricScoreStatus.DRAINING:
                        return True
                return False
            case WeightedMetricScoreStatus.READY:
                match next_:
                    case WeightedMetricScoreStatus.DRAINING:
                        return True
                return False
            case WeightedMetricScoreStatus.DRAINING:
                match next_:
                    case WeightedMetricScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedMetricScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted metric score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_load(self) -> float:
        return round(self.floor_value * float(self.capacity), 2)

    def copy(self) -> WeightedMetricScore:
        return WeightedMetricScore(
            code=self.code,
            title=self.title,
            visible=self.visible,
            approved=self.approved,
            archived=self.archived,
            capacity=self.capacity,
            reviewer=self.reviewer,
            floor_value=self.floor_value,
            owner_team=self.owner_team,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_metric_score(code: str, title: str) -> WeightedMetricScore:
    """Starts a weighted metric score in status idle."""
    return WeightedMetricScore(
        code=code,
        title=title,
        visible=False,
        approved=False,
        archived=False,
        capacity=0,
        reviewer="",
        floor_value=0.0,
        owner_team="",
        priority=0,
        status=WeightedMetricScoreStatus.IDLE,
    )


class WeightedMetricScoreRule(Protocol):
    """A rule a weighted metric score must pass. Check returns its problems, or none."""

    def check(self, item: WeightedMetricScore) -> list[str]: ...


@dataclass
class WeightedMetricScoreReviewerLengthRule:
    max_length: int

    def check(self, item: WeightedMetricScore) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMetricScoreCodeLengthRule:
    max_length: int

    def check(self, item: WeightedMetricScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMetricScoreRequiredTitleRule:
    message: str

    def check(self, item: WeightedMetricScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedMetricScorePriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedMetricScore) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class WeightedMetricScoreValidator:
    """Runs every rule of a weighted metric score."""

    rules: list[WeightedMetricScoreRule]

    def validate(self, item: WeightedMetricScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedMetricScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedMetricScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_metric_score_validator() -> WeightedMetricScoreValidator:
    return WeightedMetricScoreValidator(
        rules=[WeightedMetricScoreReviewerLengthRule(max_length=64), WeightedMetricScoreCodeLengthRule(max_length=120), WeightedMetricScoreRequiredTitleRule(message="weighted metric score needs this field"), WeightedMetricScorePriorityRangeRule(min=255, max=86400)],
    )


class WeightedMetricScoreStore(Protocol):
    """Keeps weighted metric scores by code."""

    def find(self, code: str) -> WeightedMetricScore | None: ...

    def save(self, item: WeightedMetricScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedMetricScore]: ...


@dataclass
class MemoryWeightedMetricScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedMetricScore]
    order: list[str]

    def find(self, code: str) -> WeightedMetricScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedMetricScore) -> None:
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

    def list(self) -> list[WeightedMetricScore]:
        out: list[WeightedMetricScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_metric_score_store() -> WeightedMetricScoreStore:
    return MemoryWeightedMetricScoreStore(items={}, order=[])


@dataclass
class CachedWeightedMetricScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedMetricScoreStore
    entries: dict[str, WeightedMetricScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedMetricScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedMetricScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedMetricScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedMetricScore]:
        return self.inner.list()


def new_cached_weighted_metric_score_store(
    inner: MemoryWeightedMetricScoreStore,
    ttl: int,
    clock: Clock,
) -> WeightedMetricScoreStore:
    return CachedWeightedMetricScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedMetricScoreQuery:
    """Selects weighted metric scores. Empty fields match all."""

    owner_team: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedMetricScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedMetricScore]) -> list[WeightedMetricScore]:
        matched: list[WeightedMetricScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_metric_scores(
    store: WeightedMetricScoreStore,
    query: WeightedMetricScoreQuery,
) -> list[WeightedMetricScore]:
    return query.apply(store.list())


@dataclass
class WeightedMetricScoreView:
    """How screens and exports show a weighted metric score."""

    code_text: str
    title_text: str
    visible: str
    approved: str
    archived: str
    capacity_text: str
    reviewer: str
    floor_value: str
    owner_team: str
    priority: str
    status_label: str


def to_weighted_metric_score_view(item: WeightedMetricScore) -> WeightedMetricScoreView:
    return WeightedMetricScoreView(
        code_text=item.code,
        title_text=truncate(item.title, 120),
        visible=f"{item.visible}",
        approved=f"{item.approved}",
        archived=f"{item.archived}",
        capacity_text=str(item.capacity),
        reviewer=truncate(item.reviewer, 64),
        floor_value=format(item.floor_value, ".2f"),
        owner_team=item.owner_team,
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_metric_score_views(items: list[WeightedMetricScore]) -> list[WeightedMetricScoreView]:
    views: list[WeightedMetricScoreView] = []
    for item in items:
        views.append(to_weighted_metric_score_view(item))
    return views


def sum_weighted_metric_score_view(view: WeightedMetricScoreView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_floor_value = float(view.floor_value)
    parsed_priority = int(view.priority)
    return float(parsed_capacity) + parsed_floor_value + float(parsed_priority)


@dataclass
class WeightedMetricScoreReport:
    """Totals of weighted metric scores by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_weighted_metric_score_report(
    title: str,
    items: list[WeightedMetricScore],
    clock: Clock,
) -> WeightedMetricScoreReport:
    groups: dict[str, list[WeightedMetricScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedMetricScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return WeightedMetricScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_weighted_metric_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-metric-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_metric_score_code(code: str) -> str:
    """Puts a weighted metric score code in its canonical WMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WMS-"):
        return clean
    return f"WMS-{clean.replace(' ', '-')}"


def weighted_metric_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_weighted_metric_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
