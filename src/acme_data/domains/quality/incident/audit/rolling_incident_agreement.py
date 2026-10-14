"""Rolling incident agreements: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingIncidentAgreementStatus(StrEnum):
    """Where a rolling incident agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingIncidentAgreement:
    """The record of a rolling incident agreement and its current status."""

    code: str
    title: str
    version: int
    job_id: str
    attributes: dict[str, str]
    unit: str
    quantity: int
    archived: bool
    limit: int
    status: RollingIncidentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingIncidentAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingIncidentAgreementStatus) -> bool:
        match self.status:
            case RollingIncidentAgreementStatus.PROPOSED:
                return next_ == RollingIncidentAgreementStatus.WITHDRAWN
            case RollingIncidentAgreementStatus.APPROVED:
                match next_:
                    case RollingIncidentAgreementStatus.REJECTED:
                        return True
                return False
            case RollingIncidentAgreementStatus.REJECTED:
                return next_ == RollingIncidentAgreementStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingIncidentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling incident agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.version) * float(self.limit), 2)

    def copy(self) -> RollingIncidentAgreement:
        return RollingIncidentAgreement(
            code=self.code,
            title=self.title,
            version=self.version,
            job_id=self.job_id,
            attributes=self.attributes,
            unit=self.unit,
            quantity=self.quantity,
            archived=self.archived,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_rolling_incident_agreement(code: str, title: str) -> RollingIncidentAgreement:
    """Starts a rolling incident agreement in status proposed."""
    return RollingIncidentAgreement(
        code=code,
        title=title,
        version=0,
        job_id="",
        attributes={},
        unit="",
        quantity=0,
        archived=False,
        limit=0,
        status=RollingIncidentAgreementStatus.PROPOSED,
    )


class RollingIncidentAgreementRule(Protocol):
    """A rule a rolling incident agreement must pass. Check returns its problems, or none."""

    def check(self, item: RollingIncidentAgreement) -> list[str]: ...


@dataclass
class RollingIncidentAgreementTitleLengthRule:
    max_length: int

    def check(self, item: RollingIncidentAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIncidentAgreementQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RollingIncidentAgreement) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingIncidentAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RollingIncidentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class RollingIncidentAgreementValidator:
    """Runs every rule of a rolling incident agreement."""

    rules: list[RollingIncidentAgreementRule]

    def validate(self, item: RollingIncidentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingIncidentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingIncidentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_incident_agreement_validator() -> RollingIncidentAgreementValidator:
    return RollingIncidentAgreementValidator(
        rules=[RollingIncidentAgreementTitleLengthRule(max_length=80), RollingIncidentAgreementQuantityRangeRule(min=32, max=3600), RollingIncidentAgreementAllowedCodeRule(allowed=["weighted", "default", "adaptive"])],
    )


class RollingIncidentAgreementModifier(Protocol):
    """One step of the rolling incident agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingIncidentAgreement, value: float) -> float: ...


@dataclass
class RoundingRollingIncidentAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingIncidentAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingIncidentAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingIncidentAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitRollingIncidentAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RollingIncidentAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingIncidentAgreementVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: RollingIncidentAgreement, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumRollingIncidentAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingIncidentAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingIncidentAgreementEngine:
    """Runs the rolling incident agreement steps in order and keeps a trace of each."""

    steps: list[RollingIncidentAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingIncidentAgreement) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingIncidentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_incident_agreement_engine() -> RollingIncidentAgreementEngine:
    return RollingIncidentAgreementEngine(
        steps=[RoundingRollingIncidentAgreementAdjuster(step=5.0), PercentRollingIncidentAgreementAdjuster(percent=6.8), UnitRollingIncidentAgreementAdjuster(factors={"south": 1.16, "east": 1.26}), RollingIncidentAgreementVersionOffsetAdjuster(weight=1.68), MinimumRollingIncidentAgreementAdjuster(minimum=30.7)],
        trace=[],
        floor=0.9,
        ceiling=43031.0,
    )


@dataclass
class RollingIncidentAgreementView:
    """How screens and exports show a rolling incident agreement."""

    code: str
    title: str
    version: str
    job_id_text: str
    unit_text: str
    quantity: str
    archived: str
    limit_text: str
    status_label: str


def to_rolling_incident_agreement_view(item: RollingIncidentAgreement) -> RollingIncidentAgreementView:
    return RollingIncidentAgreementView(
        code=item.code,
        title=truncate(item.title, 80),
        version=str(item.version),
        job_id_text=item.job_id,
        unit_text=item.unit,
        quantity=str(item.quantity),
        archived=f"{item.archived}",
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_incident_agreement_views(
    items: list[RollingIncidentAgreement],
) -> list[RollingIncidentAgreementView]:
    views: list[RollingIncidentAgreementView] = []
    for item in items:
        views.append(to_rolling_incident_agreement_view(item))
    return views


def sum_rolling_incident_agreement_view(view: RollingIncidentAgreementView) -> float:
    parsed_version = int(view.version)
    parsed_quantity = int(view.quantity)
    parsed_limit = int(view.limit_text)
    return float(parsed_version) + float(parsed_quantity) + float(parsed_limit)


@dataclass
class RollingIncidentAgreementReport:
    """Totals of rolling incident agreements by unit."""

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


def build_rolling_incident_agreement_report(
    title: str,
    items: list[RollingIncidentAgreement],
    clock: Clock,
) -> RollingIncidentAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingIncidentAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rolling_incident_agreement_code(code: str) -> str:
    """Puts a rolling incident agreement code in its canonical RIA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RIA-"):
        return clean
    return f"RIA-{clean.replace(' ', '-')}"


def probe_rolling_incident_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-incident-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
