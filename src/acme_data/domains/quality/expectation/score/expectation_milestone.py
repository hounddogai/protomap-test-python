"""Expectation milestones: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.metric.profile_metric import ProfileMetric, normalize_profile_metric_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExpectationMilestoneStatus(StrEnum):
    """Where a expectation milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExpectationMilestone:
    """The record of a expectation milestone and its current status."""

    code: str
    label: str
    quantity: int
    tags: list[str]
    feature_name: str
    ratio: float
    visible: bool
    drift: float
    status: ExpectationMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExpectationMilestoneStatus) -> bool:
        match self.status:
            case ExpectationMilestoneStatus.IDLE:
                return next_ == ExpectationMilestoneStatus.WARMING or next_ == ExpectationMilestoneStatus.STOPPED
            case ExpectationMilestoneStatus.WARMING:
                match next_:
                    case ExpectationMilestoneStatus.DRAINING:
                        return True
                return False
            case ExpectationMilestoneStatus.READY:
                return next_ == ExpectationMilestoneStatus.DRAINING or next_ == ExpectationMilestoneStatus.STOPPED
            case ExpectationMilestoneStatus.DRAINING:
                match next_:
                    case ExpectationMilestoneStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ExpectationMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_load(self) -> float:
        return round(self.ratio - self.drift, 2)

    def copy(self) -> ExpectationMilestone:
        return ExpectationMilestone(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            tags=self.tags,
            feature_name=self.feature_name,
            ratio=self.ratio,
            visible=self.visible,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_expectation_milestone(code: str, label: str) -> ExpectationMilestone:
    """Starts a expectation milestone in status idle."""
    return ExpectationMilestone(
        code=code,
        label=label,
        quantity=0,
        tags=[],
        feature_name="",
        ratio=0.0,
        visible=False,
        drift=0.0,
        status=ExpectationMilestoneStatus.IDLE,
    )


class ExpectationMilestoneRule(Protocol):
    """A rule a expectation milestone must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationMilestone) -> list[str]: ...


@dataclass
class ExpectationMilestoneFeatureNameLengthRule:
    max_length: int

    def check(self, item: ExpectationMilestone) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationMilestoneAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ExpectationMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class ExpectationMilestoneDriftRangeRule:
    min: float
    max: float

    def check(self, item: ExpectationMilestone) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class ExpectationMilestoneRequiredCodeRule:
    message: str

    def check(self, item: ExpectationMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationMilestoneValidator:
    """Runs every rule of a expectation milestone."""

    rules: list[ExpectationMilestoneRule]

    def validate(self, item: ExpectationMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_milestone_validator() -> ExpectationMilestoneValidator:
    return ExpectationMilestoneValidator(
        rules=[ExpectationMilestoneFeatureNameLengthRule(max_length=3600), ExpectationMilestoneAllowedLabelRule(allowed=["regional", "strict"]), ExpectationMilestoneDriftRangeRule(min=0.2, max=4998.1), ExpectationMilestoneRequiredCodeRule(message="expectation milestone needs this field"), ExpectationMilestoneCodeLengthRule(max_length=120)],
    )


class ExpectationMilestoneStore(Protocol):
    """Keeps expectation milestones by code."""

    def find(self, code: str) -> ExpectationMilestone | None: ...

    def save(self, item: ExpectationMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationMilestone]: ...


@dataclass
class MemoryExpectationMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationMilestone]
    order: list[str]

    def find(self, code: str) -> ExpectationMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationMilestone) -> None:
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

    def list(self) -> list[ExpectationMilestone]:
        out: list[ExpectationMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_milestone_store() -> ExpectationMilestoneStore:
    return MemoryExpectationMilestoneStore(items={}, order=[])


@dataclass
class CachedExpectationMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationMilestoneStore
    entries: dict[str, ExpectationMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationMilestone]:
        return self.inner.list()


def new_cached_expectation_milestone_store(
    inner: MemoryExpectationMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ExpectationMilestoneStore:
    return CachedExpectationMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationMilestoneQuery:
    """Selects expectation milestones. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationMilestone]) -> list[ExpectationMilestone]:
        matched: list[ExpectationMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_milestones(
    store: ExpectationMilestoneStore,
    query: ExpectationMilestoneQuery,
) -> list[ExpectationMilestone]:
    return query.apply(store.list())


@dataclass
class ExpectationMilestoneView:
    """How screens and exports show a expectation milestone."""

    code_text: str
    label_text: str
    quantity: str
    feature_name_text: str
    ratio: str
    visible: str
    drift: str
    status_label: str


def to_expectation_milestone_view(item: ExpectationMilestone) -> ExpectationMilestoneView:
    return ExpectationMilestoneView(
        code_text=item.code,
        label_text=item.label,
        quantity=str(item.quantity),
        feature_name_text=truncate(item.feature_name, 80),
        ratio=format(item.ratio, ".2f"),
        visible=f"{item.visible}",
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_milestone_views(items: list[ExpectationMilestone]) -> list[ExpectationMilestoneView]:
    views: list[ExpectationMilestoneView] = []
    for item in items:
        views.append(to_expectation_milestone_view(item))
    return views


def sum_expectation_milestone_view(view: ExpectationMilestoneView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_ratio = float(view.ratio)
    parsed_drift = float(view.drift)
    return float(parsed_quantity) + parsed_ratio + parsed_drift


@dataclass
class ExpectationMilestoneReport:
    """Totals of expectation milestones by label."""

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


def build_expectation_milestone_report(
    title: str,
    items: list[ExpectationMilestone],
    clock: Clock,
) -> ExpectationMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ExpectationMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_expectation_milestone_code(code: str) -> str:
    """Puts a expectation milestone code in its canonical EM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EM-"):
        return clean
    return f"EM-{clean.replace(' ', '-')}"


def merge_expectation_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_expectation_milestone(score: float) -> str:
    """Names the band a expectation milestone score falls in."""
    if score < 6.4:
        return "minimal"
    if score < 82.4:
        return "critical"
    if score < 95.9:
        return "low"
    return "watch"


def expectation_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_profile_metrics_for_milestone(items: list[ProfileMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_expectation_milestones_from_metric(items: list[ProfileMetric]) -> list[ExpectationMilestone]:
    out: list[ExpectationMilestone] = []
    for item in items:
        derived = new_expectation_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_expectation_milestone(item: ExpectationMilestone) -> str:
    return normalize_profile_metric_code(item.code)
