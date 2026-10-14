"""Legacy cell run variances: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.threshold.batched_schedule_target import batched_schedule_target_weight
from acme_data.domains.notebooks.schedule.threshold.tiered_schedule_threshold import TieredScheduleThreshold
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCellRunVarianceStatus(StrEnum):
    """Where a legacy cell run variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyCellRunVariance:
    """A legacy cell run variance as the cell run team keeps it."""

    code: str
    name: str
    capacity: int
    grace_days: int
    contact_email: str
    region: str
    owner_id: str
    reviewer: str
    threshold: float
    sample_rate: float
    cost: float
    status: LegacyCellRunVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCellRunVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyCellRunVarianceStatus) -> bool:
        match self.status:
            case LegacyCellRunVarianceStatus.PROPOSED:
                return next_ == LegacyCellRunVarianceStatus.WITHDRAWN
            case LegacyCellRunVarianceStatus.APPROVED:
                match next_:
                    case LegacyCellRunVarianceStatus.REJECTED | LegacyCellRunVarianceStatus.WITHDRAWN:
                        return True
                return False
            case LegacyCellRunVarianceStatus.REJECTED:
                return next_ == LegacyCellRunVarianceStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyCellRunVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cell run variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(self.threshold - float(self.capacity), 2)

    def copy(self) -> LegacyCellRunVariance:
        return LegacyCellRunVariance(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            grace_days=self.grace_days,
            contact_email=self.contact_email,
            region=self.region,
            owner_id=self.owner_id,
            reviewer=self.reviewer,
            threshold=self.threshold,
            sample_rate=self.sample_rate,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_cell_run_variance(code: str, name: str) -> LegacyCellRunVariance:
    """Starts a legacy cell run variance in status proposed."""
    return LegacyCellRunVariance(
        code=code,
        name=name,
        capacity=0,
        grace_days=0,
        contact_email="",
        region="",
        owner_id="",
        reviewer="",
        threshold=0.0,
        sample_rate=0.0,
        cost=0.0,
        status=LegacyCellRunVarianceStatus.PROPOSED,
    )


class LegacyCellRunVarianceRule(Protocol):
    """A rule a legacy cell run variance must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCellRunVariance) -> list[str]: ...


@dataclass
class LegacyCellRunVarianceRequiredNameRule:
    message: str

    def check(self, item: LegacyCellRunVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCellRunVarianceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCellRunVariance) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class LegacyCellRunVarianceSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCellRunVariance) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class LegacyCellRunVarianceValidator:
    """Runs every rule of a legacy cell run variance."""

    rules: list[LegacyCellRunVarianceRule]

    def validate(self, item: LegacyCellRunVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCellRunVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCellRunVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cell_run_variance_validator() -> LegacyCellRunVarianceValidator:
    return LegacyCellRunVarianceValidator(
        rules=[LegacyCellRunVarianceRequiredNameRule(message="legacy cell run variance needs an entry"), LegacyCellRunVarianceGraceDaysRangeRule(min=16, max=86400), LegacyCellRunVarianceSampleRateRangeRule(min=3.3, max=640.4)],
    )


@dataclass
class LegacyCellRunVarianceReport:
    """Totals of legacy cell run variances by region."""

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


def build_legacy_cell_run_variance_report(
    title: str,
    items: list[LegacyCellRunVariance],
    clock: Clock,
) -> LegacyCellRunVarianceReport:
    groups: dict[str, list[LegacyCellRunVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyCellRunVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return LegacyCellRunVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_legacy_cell_run_variance_code(code: str) -> str:
    """Puts a legacy cell run variance code in its canonical LCRV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCRV-"):
        return clean
    return f"LCRV-{clean.replace(' ', '-')}"


def legacy_cell_run_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def legacy_cell_run_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_tiered_schedule_thresholds_for_variance(items: list[TieredScheduleThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_cell_run_variances_from_threshold(
    items: list[TieredScheduleThreshold],
) -> list[LegacyCellRunVariance]:
    out: list[LegacyCellRunVariance] = []
    for item in items:
        derived = new_legacy_cell_run_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_legacy_cell_run_variance(item: LegacyCellRunVariance) -> float:
    return batched_schedule_target_weight(8, True)
