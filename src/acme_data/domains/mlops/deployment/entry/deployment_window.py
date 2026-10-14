"""Deployment windows: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_override.default_shadow_override import DefaultShadowOverride
from acme_data.domains.mlops.shadow.shadow_override.scheduled_shadow_override import (
    normalize_scheduled_shadow_override_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentWindowStatus(StrEnum):
    """Where a deployment window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentWindow:
    """A deployment window as the deployment team keeps it."""

    code: str
    label: str
    score: float
    minimum: float
    ratio: float
    unit: str
    status: DeploymentWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentWindowStatus) -> bool:
        match self.status:
            case DeploymentWindowStatus.PLANNED:
                return next_ == DeploymentWindowStatus.SCHEDULED or next_ == DeploymentWindowStatus.CANCELLED
            case DeploymentWindowStatus.SCHEDULED:
                return next_ == DeploymentWindowStatus.IN_PROGRESS
            case DeploymentWindowStatus.IN_PROGRESS:
                return next_ == DeploymentWindowStatus.COMPLETED or next_ == DeploymentWindowStatus.CANCELLED
            case DeploymentWindowStatus.COMPLETED:
                match next_:
                    case DeploymentWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(self.minimum * self.score, 2)

    def copy(self) -> DeploymentWindow:
        return DeploymentWindow(
            code=self.code,
            label=self.label,
            score=self.score,
            minimum=self.minimum,
            ratio=self.ratio,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_deployment_window(code: str, label: str) -> DeploymentWindow:
    """Starts a deployment window in status planned."""
    return DeploymentWindow(
        code=code,
        label=label,
        score=0.0,
        minimum=0.0,
        ratio=0.0,
        unit="",
        status=DeploymentWindowStatus.PLANNED,
    )


class DeploymentWindowRule(Protocol):
    """A rule a deployment window must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentWindow) -> list[str]: ...


@dataclass
class DeploymentWindowAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DeploymentWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class DeploymentWindowRequiredCodeRule:
    message: str

    def check(self, item: DeploymentWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentWindowRequiredLabelRule:
    message: str

    def check(self, item: DeploymentWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentWindowRequiredUnitRule:
    message: str

    def check(self, item: DeploymentWindow) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentWindowRatioRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentWindow) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class DeploymentWindowCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentWindowValidator:
    """Runs every rule of a deployment window."""

    rules: list[DeploymentWindowRule]

    def validate(self, item: DeploymentWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_window_validator() -> DeploymentWindowValidator:
    return DeploymentWindowValidator(
        rules=[DeploymentWindowAllowedLabelRule(allowed=["weighted"]), DeploymentWindowRequiredCodeRule(message="deployment window needs this field"), DeploymentWindowRequiredLabelRule(message="deployment window needs an entry"), DeploymentWindowRequiredUnitRule(message="deployment window needs an entry"), DeploymentWindowRatioRangeRule(min=9.9, max=3599.6), DeploymentWindowCodeLengthRule(max_length=120)],
    )


class DeploymentWindowStore(Protocol):
    """Keeps deployment windows by code."""

    def find(self, code: str) -> DeploymentWindow | None: ...

    def save(self, item: DeploymentWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentWindow]: ...


@dataclass
class MemoryDeploymentWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentWindow]
    order: list[str]

    def find(self, code: str) -> DeploymentWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentWindow) -> None:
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

    def list(self) -> list[DeploymentWindow]:
        out: list[DeploymentWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_window_store() -> DeploymentWindowStore:
    return MemoryDeploymentWindowStore(items={}, order=[])


@dataclass
class CachedDeploymentWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentWindowStore
    entries: dict[str, DeploymentWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentWindow]:
        return self.inner.list()


def new_cached_deployment_window_store(
    inner: MemoryDeploymentWindowStore,
    ttl: int,
    clock: Clock,
) -> DeploymentWindowStore:
    return CachedDeploymentWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentWindowQuery:
    """Selects deployment windows. Empty fields match all."""

    unit: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentWindow) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentWindow]) -> list[DeploymentWindow]:
        matched: list[DeploymentWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_windows(store: DeploymentWindowStore, query: DeploymentWindowQuery) -> list[DeploymentWindow]:
    return query.apply(store.list())


@dataclass
class DeploymentWindowView:
    """How screens and exports show a deployment window."""

    code: str
    label_text: str
    score: str
    minimum_text: str
    ratio: str
    unit: str
    status_label: str


def to_deployment_window_view(item: DeploymentWindow) -> DeploymentWindowView:
    return DeploymentWindowView(
        code=item.code,
        label_text=truncate(item.label, 64),
        score=format(item.score, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        ratio=format(item.ratio, ".2f"),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_window_views(items: list[DeploymentWindow]) -> list[DeploymentWindowView]:
    views: list[DeploymentWindowView] = []
    for item in items:
        views.append(to_deployment_window_view(item))
    return views


def sum_deployment_window_view(view: DeploymentWindowView) -> float:
    parsed_score = float(view.score)
    parsed_minimum = float(view.minimum_text)
    parsed_ratio = float(view.ratio)
    return parsed_score + parsed_minimum + parsed_ratio


@dataclass
class DeploymentWindowReport:
    """Totals of deployment windows by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_deployment_window_report(
    title: str,
    items: list[DeploymentWindow],
    clock: Clock,
) -> DeploymentWindowReport:
    groups: dict[str, list[DeploymentWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return DeploymentWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_deployment_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def deployment_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def deployment_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 761.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 761.0:
            break
        spent += amount
        accepted += 1
    return accepted


def deployment_window_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_default_shadow_overrides_for_window(items: list[DefaultShadowOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_deployment_windows_from_override(items: list[DefaultShadowOverride]) -> list[DeploymentWindow]:
    out: list[DeploymentWindow] = []
    for item in items:
        derived = new_deployment_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_deployment_window(item: DeploymentWindow) -> str:
    return normalize_scheduled_shadow_override_code(item.code)
