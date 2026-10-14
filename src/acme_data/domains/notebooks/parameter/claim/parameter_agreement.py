"""Parameter agreements: the record, its validation rules, calculation, views, reports, and policies."""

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


class ParameterAgreementStatus(StrEnum):
    """Where a parameter agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterAgreement:
    """A parameter agreement as the parameter team keeps it."""

    code: str
    title: str
    archived: bool
    schema_version: int
    notes: str
    quantity: int
    freshness_hours: int
    status: ParameterAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterAgreementStatus) -> bool:
        match self.status:
            case ParameterAgreementStatus.REQUESTED:
                return next_ == ParameterAgreementStatus.GRANTED or next_ == ParameterAgreementStatus.EXPIRED
            case ParameterAgreementStatus.GRANTED:
                match next_:
                    case ParameterAgreementStatus.REVOKED:
                        return True
                return False
            case ParameterAgreementStatus.REVOKED:
                return next_ == ParameterAgreementStatus.EXPIRED
        return False

    def move_to(self, next_: ParameterAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_value(self) -> float:
        return round(float(self.freshness_hours) - float(self.schema_version), 2)

    def copy(self) -> ParameterAgreement:
        return ParameterAgreement(
            code=self.code,
            title=self.title,
            archived=self.archived,
            schema_version=self.schema_version,
            notes=self.notes,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_agreement(code: str, title: str) -> ParameterAgreement:
    """Starts a parameter agreement in status requested."""
    return ParameterAgreement(
        code=code,
        title=title,
        archived=False,
        schema_version=0,
        notes="",
        quantity=0,
        freshness_hours=0,
        status=ParameterAgreementStatus.REQUESTED,
    )


class ParameterAgreementRule(Protocol):
    """A rule a parameter agreement must pass. Check returns its problems, or none."""

    def check(self, item: ParameterAgreement) -> list[str]: ...


@dataclass
class ParameterAgreementRequiredTitleRule:
    message: str

    def check(self, item: ParameterAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterAgreementFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ParameterAgreement) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterAgreementAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ParameterAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class ParameterAgreementTitleLengthRule:
    max_length: int

    def check(self, item: ParameterAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterAgreementRequiredCodeRule:
    message: str

    def check(self, item: ParameterAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterAgreementValidator:
    """Runs every rule of a parameter agreement."""

    rules: list[ParameterAgreementRule]

    def validate(self, item: ParameterAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_agreement_validator() -> ParameterAgreementValidator:
    return ParameterAgreementValidator(
        rules=[ParameterAgreementRequiredTitleRule(message="parameter agreement needs an entry"), ParameterAgreementFreshnessHoursRangeRule(min=16, max=3600), ParameterAgreementAllowedTitleRule(allowed=[]), ParameterAgreementTitleLengthRule(max_length=120), ParameterAgreementRequiredCodeRule(message="parameter agreement needs this field")],
    )


class ParameterAgreementStep(Protocol):
    """One step of the parameter agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterAgreement, value: float) -> float: ...


@dataclass
class CapParameterAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumParameterAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredParameterAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ParameterAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleParameterAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ParameterAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentParameterAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterAgreementEngine:
    """Runs the parameter agreement steps in order and keeps a trace of each."""

    steps: list[ParameterAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ParameterAgreement) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_parameter_agreement_engine() -> ParameterAgreementEngine:
    return ParameterAgreementEngine(
        steps=[CapParameterAgreementAdjuster(cap=10711.0), MinimumParameterAgreementAdjuster(minimum=46.1), TieredParameterAgreementAdjuster(bounds=[2740.0, 5895.0, 8689.0], rates=[1.0, 0.89, 0.89]), TitleParameterAgreementAdjuster(factors={"retail": 1.24}), PercentParameterAgreementAdjuster(percent=-21.4)],
        trace=[],
        floor=1.5,
        ceiling=28454.6,
    )


@dataclass
class ParameterAgreementView:
    """How screens and exports show a parameter agreement."""

    code: str
    title_text: str
    archived_text: str
    schema_version: str
    notes: str
    quantity: str
    freshness_hours: str
    status_label: str


def to_parameter_agreement_view(item: ParameterAgreement) -> ParameterAgreementView:
    return ParameterAgreementView(
        code=item.code,
        title_text=truncate(item.title, 40),
        archived_text=f"{item.archived}",
        schema_version=str(item.schema_version),
        notes=item.notes,
        quantity=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_agreement_views(items: list[ParameterAgreement]) -> list[ParameterAgreementView]:
    views: list[ParameterAgreementView] = []
    for item in items:
        views.append(to_parameter_agreement_view(item))
    return views


def sum_parameter_agreement_view(view: ParameterAgreementView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_quantity = int(view.quantity)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_schema_version) + float(parsed_quantity) + float(parsed_freshness_hours)


@dataclass
class ParameterAgreementReport:
    """Totals of parameter agreements by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_parameter_agreement_report(
    title: str,
    items: list[ParameterAgreement],
    clock: Clock,
) -> ParameterAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return ParameterAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def parameter_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def parameter_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_parameter_agreement(score: float) -> str:
    """Names the band a parameter agreement score falls in."""
    if score < 14.9:
        return "low"
    if score < 41.8:
        return "watch"
    if score < 76.5:
        return "minimal"
    if score < 87.2:
        return "high"
    return "critical"


def probe_parameter_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
