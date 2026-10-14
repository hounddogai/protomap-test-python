"""Default parameter quotas: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_estimate.batched_parameter_batch import (
    batched_parameter_batch_bucket,
)
from acme_data.domains.notebooks.parameter.parameter_estimate.regional_parameter_estimate import (
    RegionalParameterEstimate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultParameterQuotaStatus(StrEnum):
    """Where a default parameter quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultParameterQuota:
    """A default parameter quota as the parameter team keeps it."""

    code: str
    name: str
    revision: int
    model_id: str
    timezone: str
    retries: int
    approved: bool
    status: DefaultParameterQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultParameterQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultParameterQuotaStatus) -> bool:
        match self.status:
            case DefaultParameterQuotaStatus.IDLE:
                return next_ == DefaultParameterQuotaStatus.DRAINING
            case DefaultParameterQuotaStatus.WARMING:
                match next_:
                    case DefaultParameterQuotaStatus.READY | DefaultParameterQuotaStatus.DRAINING:
                        return True
                return False
            case DefaultParameterQuotaStatus.READY:
                match next_:
                    case DefaultParameterQuotaStatus.DRAINING:
                        return True
                return False
            case DefaultParameterQuotaStatus.DRAINING:
                return next_ == DefaultParameterQuotaStatus.STOPPED
        return False

    def move_to(self, next_: DefaultParameterQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default parameter quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.retries) + float(self.revision), 2)

    def copy(self) -> DefaultParameterQuota:
        return DefaultParameterQuota(
            code=self.code,
            name=self.name,
            revision=self.revision,
            model_id=self.model_id,
            timezone=self.timezone,
            retries=self.retries,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_parameter_quota(code: str, name: str) -> DefaultParameterQuota:
    """Starts a default parameter quota in status idle."""
    return DefaultParameterQuota(
        code=code,
        name=name,
        revision=0,
        model_id="",
        timezone="",
        retries=0,
        approved=False,
        status=DefaultParameterQuotaStatus.IDLE,
    )


class DefaultParameterQuotaRule(Protocol):
    """A rule a default parameter quota must pass. Check returns its problems, or none."""

    def check(self, item: DefaultParameterQuota) -> list[str]: ...


@dataclass
class DefaultParameterQuotaRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DefaultParameterQuota) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class DefaultParameterQuotaTimezoneLengthRule:
    max_length: int

    def check(self, item: DefaultParameterQuota) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultParameterQuotaRequiredCodeRule:
    message: str

    def check(self, item: DefaultParameterQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultParameterQuotaCodeLengthRule:
    max_length: int

    def check(self, item: DefaultParameterQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultParameterQuotaAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: DefaultParameterQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is expired"]
        return []


@dataclass
class DefaultParameterQuotaValidator:
    """Runs every rule of a default parameter quota."""

    rules: list[DefaultParameterQuotaRule]

    def validate(self, item: DefaultParameterQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultParameterQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultParameterQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_parameter_quota_validator() -> DefaultParameterQuotaValidator:
    return DefaultParameterQuotaValidator(
        rules=[DefaultParameterQuotaRetriesRangeRule(min=255, max=3600), DefaultParameterQuotaTimezoneLengthRule(max_length=80), DefaultParameterQuotaRequiredCodeRule(message="default parameter quota needs this field"), DefaultParameterQuotaCodeLengthRule(max_length=80), DefaultParameterQuotaAllowedModelIdRule(allowed=[])],
    )


class DefaultParameterQuotaFactor(Protocol):
    """One step of the default parameter quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultParameterQuota, value: float) -> float: ...


@dataclass
class DefaultParameterQuotaRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: DefaultParameterQuota, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedDefaultParameterQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultParameterQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultParameterQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultParameterQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultParameterQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultParameterQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultParameterQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultParameterQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumDefaultParameterQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultParameterQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultParameterQuotaEngine:
    """Runs the default parameter quota steps in order and keeps a trace of each."""

    steps: list[DefaultParameterQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultParameterQuota) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultParameterQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_parameter_quota_engine(flags: Registry) -> DefaultParameterQuotaEngine:
    return DefaultParameterQuotaEngine(
        steps=[DefaultParameterQuotaRevisionOffsetAdjuster(weight=0.03), FlaggedDefaultParameterQuotaAdjuster(flags=flags, flag="default-parameter-quota-seasonal", percent=-1.9), PercentDefaultParameterQuotaAdjuster(percent=-0.0), TieredDefaultParameterQuotaAdjuster(bounds=[134.0, 773.0], rates=[1.09, 0.92]), CapDefaultParameterQuotaAdjuster(cap=871.0), MinimumDefaultParameterQuotaAdjuster(minimum=18.4)],
        trace=[],
        floor=3.0,
        ceiling=29516.7,
    )


@dataclass
class DefaultParameterQuotaView:
    """How screens and exports show a default parameter quota."""

    code_text: str
    name_text: str
    revision: str
    model_id_text: str
    timezone_text: str
    retries: str
    approved: str
    status_label: str


def to_default_parameter_quota_view(item: DefaultParameterQuota) -> DefaultParameterQuotaView:
    return DefaultParameterQuotaView(
        code_text=item.code,
        name_text=truncate(item.name, 80),
        revision=str(item.revision),
        model_id_text=item.model_id,
        timezone_text=item.timezone,
        retries=str(item.retries),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_default_parameter_quota_views(items: list[DefaultParameterQuota]) -> list[DefaultParameterQuotaView]:
    views: list[DefaultParameterQuotaView] = []
    for item in items:
        views.append(to_default_parameter_quota_view(item))
    return views


def sum_default_parameter_quota_view(view: DefaultParameterQuotaView) -> float:
    parsed_revision = int(view.revision)
    parsed_retries = int(view.retries)
    return float(parsed_revision) + float(parsed_retries)


@dataclass
class DefaultParameterQuotaReport:
    """Totals of default parameter quotas by name."""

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


def build_default_parameter_quota_report(
    title: str,
    items: list[DefaultParameterQuota],
    clock: Clock,
) -> DefaultParameterQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultParameterQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_default_parameter_quota_code(code: str) -> str:
    """Puts a default parameter quota code in its canonical DPQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DPQ-"):
        return clean
    return f"DPQ-{clean.replace(' ', '-')}"


def default_parameter_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_regional_parameter_estimates_for_quota(items: list[RegionalParameterEstimate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_default_parameter_quotas_from_estimate(
    items: list[RegionalParameterEstimate],
) -> list[DefaultParameterQuota]:
    out: list[DefaultParameterQuota] = []
    for item in items:
        derived = new_default_parameter_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_default_parameter_quota(item: DefaultParameterQuota) -> str:
    return batched_parameter_batch_bucket(item.projected_volume())
