"""Adaptive feature view targets: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveFeatureViewTargetStatus(StrEnum):
    """Where a adaptive feature view target is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveFeatureViewTarget:
    """One adaptive feature view target, with what the planners need to act on it."""

    code: str
    name: str
    tags: list[str]
    score: float
    dataset_id: str
    status: AdaptiveFeatureViewTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveFeatureViewTargetStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveFeatureViewTargetStatus) -> bool:
        match self.status:
            case AdaptiveFeatureViewTargetStatus.PLANNED:
                match next_:
                    case AdaptiveFeatureViewTargetStatus.CANCELLED:
                        return True
                return False
            case AdaptiveFeatureViewTargetStatus.SCHEDULED:
                match next_:
                    case AdaptiveFeatureViewTargetStatus.COMPLETED:
                        return True
                return False
            case AdaptiveFeatureViewTargetStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveFeatureViewTargetStatus.CANCELLED:
                        return True
                return False
            case AdaptiveFeatureViewTargetStatus.COMPLETED:
                match next_:
                    case AdaptiveFeatureViewTargetStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveFeatureViewTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive feature view target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive feature view target'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> AdaptiveFeatureViewTarget:
        return AdaptiveFeatureViewTarget(
            code=self.code,
            name=self.name,
            tags=self.tags,
            score=self.score,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_feature_view_target(code: str, name: str) -> AdaptiveFeatureViewTarget:
    """Starts a adaptive feature view target in status planned."""
    return AdaptiveFeatureViewTarget(
        code=code,
        name=name,
        tags=[],
        score=0.0,
        dataset_id="",
        status=AdaptiveFeatureViewTargetStatus.PLANNED,
    )


class AdaptiveFeatureViewTargetRule(Protocol):
    """A rule a adaptive feature view target must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveFeatureViewTarget) -> list[str]: ...


@dataclass
class AdaptiveFeatureViewTargetNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveFeatureViewTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveFeatureViewTargetScoreRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveFeatureViewTarget) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveFeatureViewTargetRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveFeatureViewTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveFeatureViewTargetRequiredDatasetIdRule:
    message: str

    def check(self, item: AdaptiveFeatureViewTarget) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveFeatureViewTargetValidator:
    """Runs every rule of a adaptive feature view target."""

    rules: list[AdaptiveFeatureViewTargetRule]

    def validate(self, item: AdaptiveFeatureViewTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveFeatureViewTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveFeatureViewTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_feature_view_target_validator() -> AdaptiveFeatureViewTargetValidator:
    return AdaptiveFeatureViewTargetValidator(
        rules=[AdaptiveFeatureViewTargetNameLengthRule(max_length=255), AdaptiveFeatureViewTargetScoreRangeRule(min=6.5, max=997.4), AdaptiveFeatureViewTargetRequiredCodeRule(message="adaptive feature view target needs this field"), AdaptiveFeatureViewTargetRequiredDatasetIdRule(message="adaptive feature view target needs this field")],
    )


class AdaptiveFeatureViewTargetStore(Protocol):
    """Keeps adaptive feature view targets by code."""

    def find(self, code: str) -> AdaptiveFeatureViewTarget | None: ...

    def save(self, item: AdaptiveFeatureViewTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveFeatureViewTarget]: ...


@dataclass
class MemoryAdaptiveFeatureViewTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveFeatureViewTarget]
    order: list[str]

    def find(self, code: str) -> AdaptiveFeatureViewTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveFeatureViewTarget) -> None:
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

    def list(self) -> list[AdaptiveFeatureViewTarget]:
        out: list[AdaptiveFeatureViewTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_feature_view_target_store() -> AdaptiveFeatureViewTargetStore:
    return MemoryAdaptiveFeatureViewTargetStore(items={}, order=[])


@dataclass
class CachedAdaptiveFeatureViewTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveFeatureViewTargetStore
    entries: dict[str, AdaptiveFeatureViewTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveFeatureViewTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveFeatureViewTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveFeatureViewTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveFeatureViewTarget]:
        return self.inner.list()


def new_cached_adaptive_feature_view_target_store(
    inner: MemoryAdaptiveFeatureViewTargetStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveFeatureViewTargetStore:
    return CachedAdaptiveFeatureViewTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveFeatureViewTargetQuery:
    """Selects adaptive feature view targets. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveFeatureViewTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveFeatureViewTarget]) -> list[AdaptiveFeatureViewTarget]:
        matched: list[AdaptiveFeatureViewTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_feature_view_targets(
    store: AdaptiveFeatureViewTargetStore,
    query: AdaptiveFeatureViewTargetQuery,
) -> list[AdaptiveFeatureViewTarget]:
    return query.apply(store.list())


@dataclass
class AdaptiveFeatureViewTargetView:
    """How screens and exports show a adaptive feature view target."""

    code: str
    name: str
    score: str
    dataset_id: str
    status_label: str


def to_adaptive_feature_view_target_view(item: AdaptiveFeatureViewTarget) -> AdaptiveFeatureViewTargetView:
    return AdaptiveFeatureViewTargetView(
        code=item.code,
        name=truncate(item.name, 40),
        score=format(item.score, ".2f"),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_feature_view_target_views(
    items: list[AdaptiveFeatureViewTarget],
) -> list[AdaptiveFeatureViewTargetView]:
    views: list[AdaptiveFeatureViewTargetView] = []
    for item in items:
        views.append(to_adaptive_feature_view_target_view(item))
    return views


def sum_adaptive_feature_view_target_view(view: AdaptiveFeatureViewTargetView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class AdaptiveFeatureViewTargetReport:
    """Totals of adaptive feature view targets by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_adaptive_feature_view_target_report(
    title: str,
    items: list[AdaptiveFeatureViewTarget],
    clock: Clock,
) -> AdaptiveFeatureViewTargetReport:
    groups: dict[str, list[AdaptiveFeatureViewTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveFeatureViewTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return AdaptiveFeatureViewTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_feature_view_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_feature_view_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def adaptive_feature_view_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.57
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_feature_view_target_code(code: str) -> str:
    """Puts a adaptive feature view target code in its canonical AFVT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AFVT-"):
        return clean
    return f"AFVT-{clean.replace(' ', '-')}"
