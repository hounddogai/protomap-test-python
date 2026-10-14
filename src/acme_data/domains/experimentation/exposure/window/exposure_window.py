"""Exposure windows: the record, its validation rules, stores, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.tier.experiment_mapping import ExperimentMapping
from acme_data.domains.experimentation.experiment.tier.experiment_metric import normalize_experiment_metric_code
from acme_data.domains.experimentation.variant.variant_record.seasonal_variant_record import (
    classify_seasonal_variant_record,
)
from acme_data.domains.experimentation.variant.variant_record.variant_bundle import VariantBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureWindowStatus(StrEnum):
    """Where a exposure window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExposureWindow:
    """The record of a exposure window and its current status."""

    code: str
    label: str
    revision: int
    active: bool
    sample_rate: float
    job_id: str
    budget: float
    status: ExposureWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExposureWindowStatus) -> bool:
        match self.status:
            case ExposureWindowStatus.OPEN:
                return next_ == ExposureWindowStatus.REOPENED or next_ == ExposureWindowStatus.ARCHIVED
            case ExposureWindowStatus.IN_REVIEW:
                match next_:
                    case ExposureWindowStatus.ARCHIVED:
                        return True
                return False
            case ExposureWindowStatus.RESOLVED:
                match next_:
                    case ExposureWindowStatus.ARCHIVED:
                        return True
                return False
            case ExposureWindowStatus.REOPENED:
                match next_:
                    case ExposureWindowStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(self.budget * self.sample_rate, 2)

    def copy(self) -> ExposureWindow:
        return ExposureWindow(
            code=self.code,
            label=self.label,
            revision=self.revision,
            active=self.active,
            sample_rate=self.sample_rate,
            job_id=self.job_id,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_exposure_window(code: str, label: str) -> ExposureWindow:
    """Starts a exposure window in status open."""
    return ExposureWindow(
        code=code,
        label=label,
        revision=0,
        active=False,
        sample_rate=0.0,
        job_id="",
        budget=0.0,
        status=ExposureWindowStatus.OPEN,
    )


class ExposureWindowRule(Protocol):
    """A rule a exposure window must pass. Check returns its problems, or none."""

    def check(self, item: ExposureWindow) -> list[str]: ...


@dataclass
class ExposureWindowCodePrefixRule:
    prefix: str

    def check(self, item: ExposureWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureWindowJobIdLengthRule:
    max_length: int

    def check(self, item: ExposureWindow) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureWindowBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ExposureWindow) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ExposureWindowRequiredLabelRule:
    message: str

    def check(self, item: ExposureWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureWindowValidator:
    """Runs every rule of a exposure window."""

    rules: list[ExposureWindowRule]

    def validate(self, item: ExposureWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_window_validator() -> ExposureWindowValidator:
    return ExposureWindowValidator(
        rules=[ExposureWindowCodePrefixRule(prefix="OPS"), ExposureWindowJobIdLengthRule(max_length=3600), ExposureWindowBudgetRangeRule(min=0.8, max=4272.4), ExposureWindowRequiredLabelRule(message="exposure window needs a value")],
    )


class ExposureWindowStore(Protocol):
    """Keeps exposure windows by code."""

    def find(self, code: str) -> ExposureWindow | None: ...

    def save(self, item: ExposureWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureWindow]: ...


@dataclass
class MemoryExposureWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureWindow]
    order: list[str]

    def find(self, code: str) -> ExposureWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureWindow) -> None:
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

    def list(self) -> list[ExposureWindow]:
        out: list[ExposureWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_window_store() -> ExposureWindowStore:
    return MemoryExposureWindowStore(items={}, order=[])


@dataclass
class CachedExposureWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureWindowStore
    entries: dict[str, ExposureWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureWindow]:
        return self.inner.list()


def new_cached_exposure_window_store(
    inner: MemoryExposureWindowStore,
    ttl: int,
    clock: Clock,
) -> ExposureWindowStore:
    return CachedExposureWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureWindowQuery:
    """Selects exposure windows. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureWindow]) -> list[ExposureWindow]:
        matched: list[ExposureWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_windows(store: ExposureWindowStore, query: ExposureWindowQuery) -> list[ExposureWindow]:
    return query.apply(store.list())


@dataclass
class ExposureWindowView:
    """How screens and exports show a exposure window."""

    code_text: str
    label_text: str
    revision: str
    active: str
    sample_rate_text: str
    job_id_text: str
    budget: str
    status_label: str


def to_exposure_window_view(item: ExposureWindow) -> ExposureWindowView:
    return ExposureWindowView(
        code_text=item.code,
        label_text=item.label,
        revision=str(item.revision),
        active=f"{item.active}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        job_id_text=item.job_id,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_window_views(items: list[ExposureWindow]) -> list[ExposureWindowView]:
    views: list[ExposureWindowView] = []
    for item in items:
        views.append(to_exposure_window_view(item))
    return views


def sum_exposure_window_view(view: ExposureWindowView) -> float:
    parsed_revision = int(view.revision)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_budget = float(view.budget)
    return float(parsed_revision) + parsed_sample_rate + parsed_budget


@dataclass
class ExposureWindowReport:
    """Totals of exposure windows by label."""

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


def build_exposure_window_report(title: str, items: list[ExposureWindow], clock: Clock) -> ExposureWindowReport:
    groups: dict[str, list[ExposureWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return ExposureWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_exposure_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def exposure_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47160.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47160.0:
            break
        spent += amount
        accepted += 1
    return accepted


def exposure_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_variant_bundles_for_window(items: list[VariantBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_exposure_windows_from_bundle(items: list[VariantBundle]) -> list[ExposureWindow]:
    out: list[ExposureWindow] = []
    for item in items:
        derived = new_exposure_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_exposure_window(item: ExposureWindow) -> str:
    return classify_seasonal_variant_record(item.effective_load())


def summarize_experiment_mappings_for_window(items: list[ExperimentMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_exposure_windows_from_mapping(items: list[ExperimentMapping]) -> list[ExposureWindow]:
    out: list[ExposureWindow] = []
    for item in items:
        derived = new_exposure_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_exposure_window(item: ExposureWindow) -> str:
    return normalize_experiment_metric_code(item.code)
