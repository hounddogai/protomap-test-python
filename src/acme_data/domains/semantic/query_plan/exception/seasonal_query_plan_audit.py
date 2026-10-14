"""Seasonal query plan audits: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalQueryPlanAuditStatus(StrEnum):
    """Where a seasonal query plan audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalQueryPlanAudit:
    """The record of a seasonal query plan audit and its current status."""

    code: str
    name: str
    window_days: int
    freshness_hours: int
    attributes: dict[str, str]
    threshold: float
    ceiling: float
    contact_email: str
    maximum: float
    revision: int
    status: SeasonalQueryPlanAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryPlanAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryPlanAuditStatus) -> bool:
        match self.status:
            case SeasonalQueryPlanAuditStatus.REQUESTED:
                return next_ == SeasonalQueryPlanAuditStatus.REVOKED or next_ == SeasonalQueryPlanAuditStatus.EXPIRED
            case SeasonalQueryPlanAuditStatus.GRANTED:
                match next_:
                    case SeasonalQueryPlanAuditStatus.EXPIRED:
                        return True
                return False
            case SeasonalQueryPlanAuditStatus.REVOKED:
                match next_:
                    case SeasonalQueryPlanAuditStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalQueryPlanAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query plan audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_load(self) -> float:
        return round(self.maximum + float(self.freshness_hours), 2)

    def copy(self) -> SeasonalQueryPlanAudit:
        return SeasonalQueryPlanAudit(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            freshness_hours=self.freshness_hours,
            attributes=self.attributes,
            threshold=self.threshold,
            ceiling=self.ceiling,
            contact_email=self.contact_email,
            maximum=self.maximum,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_query_plan_audit(code: str, name: str) -> SeasonalQueryPlanAudit:
    """Starts a seasonal query plan audit in status requested."""
    return SeasonalQueryPlanAudit(
        code=code,
        name=name,
        window_days=0,
        freshness_hours=0,
        attributes={},
        threshold=0.0,
        ceiling=0.0,
        contact_email="",
        maximum=0.0,
        revision=0,
        status=SeasonalQueryPlanAuditStatus.REQUESTED,
    )


class SeasonalQueryPlanAuditRule(Protocol):
    """A rule a seasonal query plan audit must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQueryPlanAudit) -> list[str]: ...


@dataclass
class SeasonalQueryPlanAuditAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalQueryPlanAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class SeasonalQueryPlanAuditFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalQueryPlanAudit) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalQueryPlanAuditWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalQueryPlanAudit) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class SeasonalQueryPlanAuditCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalQueryPlanAudit) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class SeasonalQueryPlanAuditValidator:
    """Runs every rule of a seasonal query plan audit."""

    rules: list[SeasonalQueryPlanAuditRule]

    def validate(self, item: SeasonalQueryPlanAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalQueryPlanAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQueryPlanAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_query_plan_audit_validator() -> SeasonalQueryPlanAuditValidator:
    return SeasonalQueryPlanAuditValidator(
        rules=[SeasonalQueryPlanAuditAllowedNameRule(allowed=["legacy"]), SeasonalQueryPlanAuditFreshnessHoursRangeRule(min=64, max=1000), SeasonalQueryPlanAuditWindowDaysRangeRule(min=64, max=80), SeasonalQueryPlanAuditCeilingRangeRule(min=9.8, max=4759.5)],
    )


class SeasonalQueryPlanAuditAdjuster(Protocol):
    """One step of the seasonal query plan audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalQueryPlanAudit, value: float) -> float: ...


@dataclass
class TieredSeasonalQueryPlanAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalQueryPlanAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentSeasonalQueryPlanAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalQueryPlanAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalQueryPlanAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalQueryPlanAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSeasonalQueryPlanAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalQueryPlanAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalQueryPlanAuditRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: SeasonalQueryPlanAudit, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedSeasonalQueryPlanAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalQueryPlanAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalQueryPlanAuditEngine:
    """Runs the seasonal query plan audit steps in order and keeps a trace of each."""

    steps: list[SeasonalQueryPlanAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalQueryPlanAudit) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalQueryPlanAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_query_plan_audit_engine(flags: Registry) -> SeasonalQueryPlanAuditEngine:
    return SeasonalQueryPlanAuditEngine(
        steps=[TieredSeasonalQueryPlanAuditAdjuster(bounds=[2704.0, 3311.0], rates=[1.12, 0.91]), PercentSeasonalQueryPlanAuditAdjuster(percent=15.0), MinimumSeasonalQueryPlanAuditAdjuster(minimum=0.1), RoundingSeasonalQueryPlanAuditAdjuster(step=0.05), SeasonalQueryPlanAuditRevisionOffsetAdjuster(weight=0.96), FlaggedSeasonalQueryPlanAuditAdjuster(flags=flags, flag="seasonal-query-plan-audit-default", percent=-3.4)],
        trace=[],
        floor=3.2,
        ceiling=66871.4,
    )


@dataclass
class SeasonalQueryPlanAuditReport:
    """Totals of seasonal query plan audits by name."""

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


def build_seasonal_query_plan_audit_report(
    title: str,
    items: list[SeasonalQueryPlanAudit],
    clock: Clock,
) -> SeasonalQueryPlanAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalQueryPlanAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_query_plan_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_seasonal_query_plan_audit_code(code: str) -> str:
    """Puts a seasonal query plan audit code in its canonical SQPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQPA-"):
        return clean
    return f"SQPA-{clean.replace(' ', '-')}"


def probe_seasonal_query_plan_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-query-plan-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
