"""Global idle cluster metrics: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalIdleClusterMetricStatus(StrEnum):
    """Where a global idle cluster metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalIdleClusterMetric:
    """One global idle cluster metric, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    score: float
    threshold: float
    revision: int
    model_id: str
    sample_rate: float
    status: GlobalIdleClusterMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalIdleClusterMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalIdleClusterMetricStatus) -> bool:
        match self.status:
            case GlobalIdleClusterMetricStatus.IDLE:
                match next_:
                    case GlobalIdleClusterMetricStatus.READY:
                        return True
                return False
            case GlobalIdleClusterMetricStatus.WARMING:
                return next_ == GlobalIdleClusterMetricStatus.READY or next_ == GlobalIdleClusterMetricStatus.STOPPED
            case GlobalIdleClusterMetricStatus.READY:
                match next_:
                    case GlobalIdleClusterMetricStatus.DRAINING | GlobalIdleClusterMetricStatus.STOPPED:
                        return True
                return False
            case GlobalIdleClusterMetricStatus.DRAINING:
                return next_ == GlobalIdleClusterMetricStatus.STOPPED
        return False

    def move_to(self, next_: GlobalIdleClusterMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global idle cluster metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'global idle cluster metric'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.score * self.sample_rate, 2)

    def copy(self) -> GlobalIdleClusterMetric:
        return GlobalIdleClusterMetric(
            code=self.code,
            name=self.name,
            currency=self.currency,
            score=self.score,
            threshold=self.threshold,
            revision=self.revision,
            model_id=self.model_id,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_idle_cluster_metric(code: str, name: str) -> GlobalIdleClusterMetric:
    """Starts a global idle cluster metric in status idle."""
    return GlobalIdleClusterMetric(
        code=code,
        name=name,
        currency="",
        score=0.0,
        threshold=0.0,
        revision=0,
        model_id="",
        sample_rate=0.0,
        status=GlobalIdleClusterMetricStatus.IDLE,
    )


class GlobalIdleClusterMetricRule(Protocol):
    """A rule a global idle cluster metric must pass. Check returns its problems, or none."""

    def check(self, item: GlobalIdleClusterMetric) -> list[str]: ...


@dataclass
class GlobalIdleClusterMetricRequiredNameRule:
    message: str

    def check(self, item: GlobalIdleClusterMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalIdleClusterMetricScoreRangeRule:
    min: float
    max: float

    def check(self, item: GlobalIdleClusterMetric) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalIdleClusterMetricSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalIdleClusterMetric) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalIdleClusterMetricValidator:
    """Runs every rule of a global idle cluster metric."""

    rules: list[GlobalIdleClusterMetricRule]

    def validate(self, item: GlobalIdleClusterMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalIdleClusterMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalIdleClusterMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_idle_cluster_metric_validator() -> GlobalIdleClusterMetricValidator:
    return GlobalIdleClusterMetricValidator(
        rules=[GlobalIdleClusterMetricRequiredNameRule(message="global idle cluster metric needs a value"), GlobalIdleClusterMetricScoreRangeRule(min=9.2, max=252.6), GlobalIdleClusterMetricSampleRateRangeRule(min=0.8, max=1129.0)],
    )


@dataclass
class GlobalIdleClusterMetricView:
    """How screens and exports show a global idle cluster metric."""

    code: str
    name: str
    currency: str
    score: str
    threshold_text: str
    revision_text: str
    model_id: str
    sample_rate_text: str
    status_label: str


def to_global_idle_cluster_metric_view(item: GlobalIdleClusterMetric) -> GlobalIdleClusterMetricView:
    return GlobalIdleClusterMetricView(
        code=item.code,
        name=item.name,
        currency=truncate(item.currency, 80),
        score=format(item.score, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        revision_text=str(item.revision),
        model_id=truncate(item.model_id, 80),
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_idle_cluster_metric_views(items: list[GlobalIdleClusterMetric]) -> list[GlobalIdleClusterMetricView]:
    views: list[GlobalIdleClusterMetricView] = []
    for item in items:
        views.append(to_global_idle_cluster_metric_view(item))
    return views


def sum_global_idle_cluster_metric_view(view: GlobalIdleClusterMetricView) -> float:
    parsed_score = float(view.score)
    parsed_threshold = float(view.threshold_text)
    parsed_revision = int(view.revision_text)
    return parsed_score + parsed_threshold + float(parsed_revision)


@dataclass
class GlobalIdleClusterMetricReport:
    """Totals of global idle cluster metrics by name."""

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


def build_global_idle_cluster_metric_report(
    title: str,
    items: list[GlobalIdleClusterMetric],
    clock: Clock,
) -> GlobalIdleClusterMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return GlobalIdleClusterMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_idle_cluster_metric_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_global_idle_cluster_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-idle-cluster-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_idle_cluster_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
