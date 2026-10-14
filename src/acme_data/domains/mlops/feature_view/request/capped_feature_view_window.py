"""Capped feature view windows: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.draft.deployment_audit import normalize_deployment_audit_code
from acme_data.domains.mlops.deployment.draft.deployment_record import DeploymentRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedFeatureViewWindowStatus(StrEnum):
    """Where a capped feature view window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedFeatureViewWindow:
    """A capped feature view window as the feature view team keeps it."""

    code: str
    label: str
    quantity: int
    owner_id: str
    schema_version: int
    country: str
    expires_at: int
    cost: float
    threshold: float
    status: CappedFeatureViewWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedFeatureViewWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedFeatureViewWindowStatus) -> bool:
        match self.status:
            case CappedFeatureViewWindowStatus.IDLE:
                match next_:
                    case CappedFeatureViewWindowStatus.DRAINING:
                        return True
                return False
            case CappedFeatureViewWindowStatus.WARMING:
                match next_:
                    case CappedFeatureViewWindowStatus.READY:
                        return True
                return False
            case CappedFeatureViewWindowStatus.READY:
                match next_:
                    case CappedFeatureViewWindowStatus.DRAINING | CappedFeatureViewWindowStatus.STOPPED:
                        return True
                return False
            case CappedFeatureViewWindowStatus.DRAINING:
                match next_:
                    case CappedFeatureViewWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedFeatureViewWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped feature view window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(float(self.quantity) * float(self.schema_version), 2)

    def copy(self) -> CappedFeatureViewWindow:
        return CappedFeatureViewWindow(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            country=self.country,
            expires_at=self.expires_at,
            cost=self.cost,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_feature_view_window(code: str, label: str) -> CappedFeatureViewWindow:
    """Starts a capped feature view window in status idle."""
    return CappedFeatureViewWindow(
        code=code,
        label=label,
        quantity=0,
        owner_id="",
        schema_version=0,
        country="",
        expires_at=0,
        cost=0.0,
        threshold=0.0,
        status=CappedFeatureViewWindowStatus.IDLE,
    )


class CappedFeatureViewWindowRule(Protocol):
    """A rule a capped feature view window must pass. Check returns its problems, or none."""

    def check(self, item: CappedFeatureViewWindow) -> list[str]: ...


@dataclass
class CappedFeatureViewWindowQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CappedFeatureViewWindow) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class CappedFeatureViewWindowOwnerIdLengthRule:
    max_length: int

    def check(self, item: CappedFeatureViewWindow) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedFeatureViewWindowCodePrefixRule:
    prefix: str

    def check(self, item: CappedFeatureViewWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedFeatureViewWindowCostRangeRule:
    min: float
    max: float

    def check(self, item: CappedFeatureViewWindow) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class CappedFeatureViewWindowValidator:
    """Runs every rule of a capped feature view window."""

    rules: list[CappedFeatureViewWindowRule]

    def validate(self, item: CappedFeatureViewWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedFeatureViewWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedFeatureViewWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_feature_view_window_validator() -> CappedFeatureViewWindowValidator:
    return CappedFeatureViewWindowValidator(
        rules=[CappedFeatureViewWindowQuantityRangeRule(min=80, max=80), CappedFeatureViewWindowOwnerIdLengthRule(max_length=3600), CappedFeatureViewWindowCodePrefixRule(prefix="ACM"), CappedFeatureViewWindowCostRangeRule(min=5.7, max=1127.9)],
    )


class CappedFeatureViewWindowModifier(Protocol):
    """One step of the capped feature view window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedFeatureViewWindow, value: float) -> float: ...


@dataclass
class MinimumCappedFeatureViewWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedFeatureViewWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCappedFeatureViewWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedFeatureViewWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedFeatureViewWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedFeatureViewWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedFeatureViewWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedFeatureViewWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryCappedFeatureViewWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CappedFeatureViewWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedFeatureViewWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedFeatureViewWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedFeatureViewWindowEngine:
    """Runs the capped feature view window steps in order and keeps a trace of each."""

    steps: list[CappedFeatureViewWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedFeatureViewWindow) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedFeatureViewWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_feature_view_window_engine(flags: Registry) -> CappedFeatureViewWindowEngine:
    return CappedFeatureViewWindowEngine(
        steps=[MinimumCappedFeatureViewWindowAdjuster(minimum=46.1), RoundingCappedFeatureViewWindowAdjuster(step=5.0), FlaggedCappedFeatureViewWindowAdjuster(flags=flags, flag="capped-feature-view-window-primary", percent=-8.3), CapCappedFeatureViewWindowAdjuster(cap=7577.0), CountryCappedFeatureViewWindowAdjuster(factors={"west": 0.83, "online": 1.25, "south": 1.37}), PercentCappedFeatureViewWindowAdjuster(percent=13.1)],
        trace=[],
        floor=0.0,
        ceiling=40176.6,
    )


@dataclass
class CappedFeatureViewWindowView:
    """How screens and exports show a capped feature view window."""

    code: str
    label_text: str
    quantity: str
    owner_id: str
    schema_version: str
    country: str
    expires_at: str
    cost: str
    threshold_text: str
    status_label: str


def to_capped_feature_view_window_view(item: CappedFeatureViewWindow) -> CappedFeatureViewWindowView:
    return CappedFeatureViewWindowView(
        code=truncate(item.code, 80),
        label_text=item.label,
        quantity=str(item.quantity),
        owner_id=item.owner_id,
        schema_version=str(item.schema_version),
        country=item.country,
        expires_at=str(item.expires_at),
        cost=format(item.cost, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_feature_view_window_views(items: list[CappedFeatureViewWindow]) -> list[CappedFeatureViewWindowView]:
    views: list[CappedFeatureViewWindowView] = []
    for item in items:
        views.append(to_capped_feature_view_window_view(item))
    return views


def sum_capped_feature_view_window_view(view: CappedFeatureViewWindowView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_schema_version = int(view.schema_version)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_quantity) + float(parsed_schema_version) + float(parsed_expires_at)


@dataclass
class CappedFeatureViewWindowReport:
    """Totals of capped feature view windows by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_capped_feature_view_window_report(
    title: str,
    items: list[CappedFeatureViewWindow],
    clock: Clock,
) -> CappedFeatureViewWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedFeatureViewWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_capped_feature_view_window(score: float) -> str:
    """Names the band a capped feature view window score falls in."""
    if score < 16.7:
        return "critical"
    if score < 50.6:
        return "watch"
    return "high"


def probe_capped_feature_view_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-feature-view-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_deployment_records_for_window(items: list[DeploymentRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_feature_view_windows_from_record(items: list[DeploymentRecord]) -> list[CappedFeatureViewWindow]:
    out: list[CappedFeatureViewWindow] = []
    for item in items:
        derived = new_capped_feature_view_window(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_capped_feature_view_window_extra(item: CappedFeatureViewWindow) -> str:
    return normalize_deployment_audit_code(item.code)
