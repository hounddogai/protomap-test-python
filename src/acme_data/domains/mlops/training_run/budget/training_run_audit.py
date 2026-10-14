"""Training run audits: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.entry.default_feature_view_preference import DefaultFeatureViewPreference
from acme_data.domains.mlops.feature_view.entry.legacy_feature_view_notice import (
    classify_legacy_feature_view_notice,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunAuditStatus(StrEnum):
    """Where a training run audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TrainingRunAudit:
    """A training run audit. Its code is unique within a tenant."""

    code: str
    name: str
    external_ref: str
    null_ratio: float
    approved: bool
    pinned: bool
    rate: float
    status: TrainingRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunAuditStatus) -> bool:
        match self.status:
            case TrainingRunAuditStatus.NEW:
                return next_ == TrainingRunAuditStatus.QUEUED or next_ == TrainingRunAuditStatus.RUNNING
            case TrainingRunAuditStatus.QUEUED:
                return next_ == TrainingRunAuditStatus.RUNNING or next_ == TrainingRunAuditStatus.DONE
            case TrainingRunAuditStatus.RUNNING:
                return next_ == TrainingRunAuditStatus.DONE or next_ == TrainingRunAuditStatus.FAILED
            case TrainingRunAuditStatus.DONE:
                return next_ == TrainingRunAuditStatus.FAILED
        return False

    def move_to(self, next_: TrainingRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_volume(self) -> float:
        return round(self.rate - self.null_ratio, 2)

    def copy(self) -> TrainingRunAudit:
        return TrainingRunAudit(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            approved=self.approved,
            pinned=self.pinned,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_training_run_audit(code: str, name: str) -> TrainingRunAudit:
    """Starts a training run audit in status new."""
    return TrainingRunAudit(
        code=code,
        name=name,
        external_ref="",
        null_ratio=0.0,
        approved=False,
        pinned=False,
        rate=0.0,
        status=TrainingRunAuditStatus.NEW,
    )


class TrainingRunAuditRule(Protocol):
    """A rule a training run audit must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunAudit) -> list[str]: ...


@dataclass
class TrainingRunAuditNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunAudit) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunAuditRateRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunAudit) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunAuditRequiredNameRule:
    message: str

    def check(self, item: TrainingRunAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TrainingRunAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class TrainingRunAuditValidator:
    """Runs every rule of a training run audit."""

    rules: list[TrainingRunAuditRule]

    def validate(self, item: TrainingRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_audit_validator() -> TrainingRunAuditValidator:
    return TrainingRunAuditValidator(
        rules=[TrainingRunAuditNullRatioRangeRule(min=3.3, max=3130.9), TrainingRunAuditRateRangeRule(min=3.3, max=4057.5), TrainingRunAuditRequiredNameRule(message="training run audit needs a value"), TrainingRunAuditAllowedCodeRule(allowed=["global", "legacy", "scheduled"])],
    )


class TrainingRunAuditStore(Protocol):
    """Keeps training run audits by code."""

    def find(self, code: str) -> TrainingRunAudit | None: ...

    def save(self, item: TrainingRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunAudit]: ...


@dataclass
class MemoryTrainingRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunAudit]
    order: list[str]

    def find(self, code: str) -> TrainingRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunAudit) -> None:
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

    def list(self) -> list[TrainingRunAudit]:
        out: list[TrainingRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_audit_store() -> TrainingRunAuditStore:
    return MemoryTrainingRunAuditStore(items={}, order=[])


@dataclass
class CachedTrainingRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunAuditStore
    entries: dict[str, TrainingRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunAudit]:
        return self.inner.list()


def new_cached_training_run_audit_store(
    inner: MemoryTrainingRunAuditStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunAuditStore:
    return CachedTrainingRunAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TrainingRunAuditQuery:
    """Selects training run audits. Empty fields match all."""

    name: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunAudit]) -> list[TrainingRunAudit]:
        matched: list[TrainingRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_audits(store: TrainingRunAuditStore, query: TrainingRunAuditQuery) -> list[TrainingRunAudit]:
    return query.apply(store.list())


class TrainingRunAuditAdjuster(Protocol):
    """One step of the training run audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunAudit, value: float) -> float: ...


@dataclass
class PercentTrainingRunAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TrainingRunAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTrainingRunAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTrainingRunAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameTrainingRunAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TrainingRunAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TrainingRunAuditRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TrainingRunAudit, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class FlaggedTrainingRunAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TrainingRunAuditEngine:
    """Runs the training run audit steps in order and keeps a trace of each."""

    steps: list[TrainingRunAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunAudit) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_audit_engine(flags: Registry) -> TrainingRunAuditEngine:
    return TrainingRunAuditEngine(
        steps=[PercentTrainingRunAuditAdjuster(percent=3.9), RoundingTrainingRunAuditAdjuster(step=0.1), MinimumTrainingRunAuditAdjuster(minimum=38.2), NameTrainingRunAuditAdjuster(factors={"west": 0.9, "east": 1.0, "north": 0.77}), TrainingRunAuditRateOffsetAdjuster(weight=0.77), FlaggedTrainingRunAuditAdjuster(flags=flags, flag="training-run-audit-fallback", percent=-6.8)],
        trace=[],
        floor=3.7,
        ceiling=85138.4,
    )


@dataclass
class TrainingRunAuditView:
    """How screens and exports show a training run audit."""

    code: str
    name: str
    external_ref_text: str
    null_ratio: str
    approved_text: str
    pinned_text: str
    rate: str
    status_label: str


def to_training_run_audit_view(item: TrainingRunAudit) -> TrainingRunAuditView:
    return TrainingRunAuditView(
        code=item.code,
        name=item.name,
        external_ref_text=item.external_ref,
        null_ratio=format(item.null_ratio, ".2f"),
        approved_text=f"{item.approved}",
        pinned_text=f"{item.pinned}",
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_audit_views(items: list[TrainingRunAudit]) -> list[TrainingRunAuditView]:
    views: list[TrainingRunAuditView] = []
    for item in items:
        views.append(to_training_run_audit_view(item))
    return views


def sum_training_run_audit_view(view: TrainingRunAuditView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_rate = float(view.rate)
    return parsed_null_ratio + parsed_rate


@dataclass
class TrainingRunAuditReport:
    """Totals of training run audits by name."""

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


def build_training_run_audit_report(
    title: str,
    items: list[TrainingRunAudit],
    clock: Clock,
) -> TrainingRunAuditReport:
    groups: dict[str, list[TrainingRunAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return TrainingRunAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def training_run_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_training_run_audit(score: float) -> str:
    """Names the band a training run audit score falls in."""
    if score < 13.4:
        return "elevated"
    if score < 35.8:
        return "ok"
    if score < 54.6:
        return "minimal"
    return "medium"


def merge_training_run_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def training_run_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_default_feature_view_preferences_for_audit(
    items: list[DefaultFeatureViewPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_training_run_audits_from_preference(items: list[DefaultFeatureViewPreference]) -> list[TrainingRunAudit]:
    out: list[TrainingRunAudit] = []
    for item in items:
        derived = new_training_run_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_training_run_audit(item: TrainingRunAudit) -> str:
    return classify_legacy_feature_view_notice(item.net_volume())
