"""Adaptive export policies: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveExportPolicyStatus(StrEnum):
    """Where a adaptive export policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveExportPolicy:
    """One adaptive export policy, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    threshold: float
    attempts: int
    region: str
    tags: list[str]
    ratio: float
    status: AdaptiveExportPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveExportPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveExportPolicyStatus) -> bool:
        match self.status:
            case AdaptiveExportPolicyStatus.DRAFT:
                match next_:
                    case AdaptiveExportPolicyStatus.ACTIVE:
                        return True
                return False
            case AdaptiveExportPolicyStatus.PENDING:
                match next_:
                    case AdaptiveExportPolicyStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveExportPolicyStatus.ACTIVE:
                match next_:
                    case AdaptiveExportPolicyStatus.SUSPENDED | AdaptiveExportPolicyStatus.CLOSED:
                        return True
                return False
            case AdaptiveExportPolicyStatus.SUSPENDED:
                return next_ == AdaptiveExportPolicyStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveExportPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive export policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_load(self) -> float:
        return round(self.threshold * self.ratio, 2)

    def copy(self) -> AdaptiveExportPolicy:
        return AdaptiveExportPolicy(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            threshold=self.threshold,
            attempts=self.attempts,
            region=self.region,
            tags=self.tags,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_export_policy(code: str, name: str) -> AdaptiveExportPolicy:
    """Starts a adaptive export policy in status draft."""
    return AdaptiveExportPolicy(
        code=code,
        name=name,
        batch_size=0,
        threshold=0.0,
        attempts=0,
        region="",
        tags=[],
        ratio=0.0,
        status=AdaptiveExportPolicyStatus.DRAFT,
    )


class AdaptiveExportPolicyAdjuster(Protocol):
    """One step of the adaptive export policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveExportPolicy, value: float) -> float: ...


@dataclass
class RoundingAdaptiveExportPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveExportPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveExportPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveExportPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentAdaptiveExportPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveExportPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveExportPolicyEngine:
    """Runs the adaptive export policy steps in order and keeps a trace of each."""

    steps: list[AdaptiveExportPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveExportPolicy) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[AdaptiveExportPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_export_policy_engine() -> AdaptiveExportPolicyEngine:
    return AdaptiveExportPolicyEngine(
        steps=[RoundingAdaptiveExportPolicyAdjuster(step=0.05), TieredAdaptiveExportPolicyAdjuster(bounds=[162.0, 276.0, 4454.0], rates=[1.15, 1.08, 0.87]), PercentAdaptiveExportPolicyAdjuster(percent=9.9)],
        trace=[],
        floor=2.5,
        ceiling=42692.4,
    )


@dataclass
class AdaptiveExportPolicyView:
    """How screens and exports show a adaptive export policy."""

    code_text: str
    name: str
    batch_size: str
    threshold_text: str
    attempts: str
    region: str
    ratio_text: str
    status_label: str


def to_adaptive_export_policy_view(item: AdaptiveExportPolicy) -> AdaptiveExportPolicyView:
    return AdaptiveExportPolicyView(
        code_text=truncate(item.code, 64),
        name=item.name,
        batch_size=str(item.batch_size),
        threshold_text=format(item.threshold, ".2f"),
        attempts=str(item.attempts),
        region=truncate(item.region, 120),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_export_policy_views(items: list[AdaptiveExportPolicy]) -> list[AdaptiveExportPolicyView]:
    views: list[AdaptiveExportPolicyView] = []
    for item in items:
        views.append(to_adaptive_export_policy_view(item))
    return views


def sum_adaptive_export_policy_view(view: AdaptiveExportPolicyView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_threshold = float(view.threshold_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_batch_size) + parsed_threshold + float(parsed_attempts)


@dataclass
class AdaptiveExportPolicyReport:
    """Totals of adaptive export policies by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_adaptive_export_policy_report(
    title: str,
    items: list[AdaptiveExportPolicy],
    clock: Clock,
) -> AdaptiveExportPolicyReport:
    groups: dict[str, list[AdaptiveExportPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveExportPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return AdaptiveExportPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_export_policy_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def adaptive_export_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_export_policy_code(code: str) -> str:
    """Puts a adaptive export policy code in its canonical AEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AEP-"):
        return clean
    return f"AEP-{clean.replace(' ', '-')}"


def probe_adaptive_export_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-export-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
