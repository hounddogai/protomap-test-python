"""Rolling snapshot templates: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_record.export_policy import ExportPolicy
from acme_data.domains.notebooks.export_item.export_record.export_tier import normalize_export_tier_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingSnapshotTemplateStatus(StrEnum):
    """Where a rolling snapshot template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingSnapshotTemplate:
    """A rolling snapshot template. Its code is unique within a tenant."""

    code: str
    label: str
    priority: int
    summary: str
    segment: str
    status: RollingSnapshotTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSnapshotTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingSnapshotTemplateStatus) -> bool:
        match self.status:
            case RollingSnapshotTemplateStatus.REQUESTED:
                match next_:
                    case RollingSnapshotTemplateStatus.REVOKED | RollingSnapshotTemplateStatus.EXPIRED:
                        return True
                return False
            case RollingSnapshotTemplateStatus.GRANTED:
                return next_ == RollingSnapshotTemplateStatus.REVOKED or next_ == RollingSnapshotTemplateStatus.EXPIRED
            case RollingSnapshotTemplateStatus.REVOKED:
                match next_:
                    case RollingSnapshotTemplateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingSnapshotTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling snapshot template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> RollingSnapshotTemplate:
        return RollingSnapshotTemplate(
            code=self.code,
            label=self.label,
            priority=self.priority,
            summary=self.summary,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_snapshot_template(code: str, label: str) -> RollingSnapshotTemplate:
    """Starts a rolling snapshot template in status requested."""
    return RollingSnapshotTemplate(
        code=code,
        label=label,
        priority=0,
        summary="",
        segment="",
        status=RollingSnapshotTemplateStatus.REQUESTED,
    )


class RollingSnapshotTemplateRule(Protocol):
    """A rule a rolling snapshot template must pass. Check returns its problems, or none."""

    def check(self, item: RollingSnapshotTemplate) -> list[str]: ...


@dataclass
class RollingSnapshotTemplateCodePrefixRule:
    prefix: str

    def check(self, item: RollingSnapshotTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingSnapshotTemplatePriorityRangeRule:
    min: int
    max: int

    def check(self, item: RollingSnapshotTemplate) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSnapshotTemplateSummaryLengthRule:
    max_length: int

    def check(self, item: RollingSnapshotTemplate) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingSnapshotTemplateRequiredSegmentRule:
    message: str

    def check(self, item: RollingSnapshotTemplate) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSnapshotTemplateAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: RollingSnapshotTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is stale"]
        return []


@dataclass
class RollingSnapshotTemplateValidator:
    """Runs every rule of a rolling snapshot template."""

    rules: list[RollingSnapshotTemplateRule]

    def validate(self, item: RollingSnapshotTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingSnapshotTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSnapshotTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_snapshot_template_validator() -> RollingSnapshotTemplateValidator:
    return RollingSnapshotTemplateValidator(
        rules=[RollingSnapshotTemplateCodePrefixRule(prefix="ACM"), RollingSnapshotTemplatePriorityRangeRule(min=80, max=120), RollingSnapshotTemplateSummaryLengthRule(max_length=64), RollingSnapshotTemplateRequiredSegmentRule(message="rolling snapshot template needs an entry"), RollingSnapshotTemplateAllowedSummaryRule(allowed=["manual"])],
    )


class RollingSnapshotTemplateModifier(Protocol):
    """One step of the rolling snapshot template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingSnapshotTemplate, value: float) -> float: ...


@dataclass
class SegmentRollingSnapshotTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RollingSnapshotTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumRollingSnapshotTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingSnapshotTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRollingSnapshotTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingSnapshotTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingSnapshotTemplatePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: RollingSnapshotTemplate, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class PercentRollingSnapshotTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingSnapshotTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingSnapshotTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingSnapshotTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingSnapshotTemplateEngine:
    """Runs the rolling snapshot template steps in order and keeps a trace of each."""

    steps: list[RollingSnapshotTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingSnapshotTemplate) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingSnapshotTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_snapshot_template_engine(flags: Registry) -> RollingSnapshotTemplateEngine:
    return RollingSnapshotTemplateEngine(
        steps=[SegmentRollingSnapshotTemplateAdjuster(factors={"online": 1.24, "west": 1.05, "north": 1.1}), MinimumRollingSnapshotTemplateAdjuster(minimum=19.4), FlaggedRollingSnapshotTemplateAdjuster(flags=flags, flag="rolling-snapshot-template-scheduled", percent=-6.4), RollingSnapshotTemplatePriorityOffsetAdjuster(weight=1.51), PercentRollingSnapshotTemplateAdjuster(percent=4.3), RoundingRollingSnapshotTemplateAdjuster(step=0.1)],
        trace=[],
        floor=2.1,
        ceiling=86887.6,
    )


@dataclass
class RollingSnapshotTemplateView:
    """How screens and exports show a rolling snapshot template."""

    code: str
    label: str
    priority: str
    summary: str
    segment: str
    status_label: str


def to_rolling_snapshot_template_view(item: RollingSnapshotTemplate) -> RollingSnapshotTemplateView:
    return RollingSnapshotTemplateView(
        code=truncate(item.code, 40),
        label=item.label,
        priority=str(item.priority),
        summary=item.summary,
        segment=truncate(item.segment, 64),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_snapshot_template_views(items: list[RollingSnapshotTemplate]) -> list[RollingSnapshotTemplateView]:
    views: list[RollingSnapshotTemplateView] = []
    for item in items:
        views.append(to_rolling_snapshot_template_view(item))
    return views


def sum_rolling_snapshot_template_view(view: RollingSnapshotTemplateView) -> float:
    parsed_priority = int(view.priority)
    return float(parsed_priority)


@dataclass
class RollingSnapshotTemplateReport:
    """Totals of rolling snapshot templates by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_rolling_snapshot_template_report(
    title: str,
    items: list[RollingSnapshotTemplate],
    clock: Clock,
) -> RollingSnapshotTemplateReport:
    groups: dict[str, list[RollingSnapshotTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingSnapshotTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RollingSnapshotTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_snapshot_template_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_rolling_snapshot_template_code(code: str) -> str:
    """Puts a rolling snapshot template code in its canonical RST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RST-"):
        return clean
    return f"RST-{clean.replace(' ', '-')}"


def classify_rolling_snapshot_template(score: float) -> str:
    """Names the band a rolling snapshot template score falls in."""
    if score < 32.1:
        return "ok"
    if score < 33.4:
        return "elevated"
    return "high"


def summarize_export_policies_for_template(items: list[ExportPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_snapshot_templates_from_policy(items: list[ExportPolicy]) -> list[RollingSnapshotTemplate]:
    out: list[RollingSnapshotTemplate] = []
    for item in items:
        derived = new_rolling_snapshot_template(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_rolling_snapshot_template_extra(item: RollingSnapshotTemplate) -> str:
    return normalize_export_tier_code(item.code)
