"""Experiment records: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.assignment.default_experiment_rollup import (
    DefaultExperimentRollup,
)
from acme_data.domains.experimentation.experiment.assignment.experiment_exception import experiment_exception_bucket
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExperimentRecordStatus(StrEnum):
    """Where a experiment record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExperimentRecord:
    """A experiment record. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    country: str
    discount: float
    version: int
    dataset_id: str
    archived: bool
    partition: str
    schema_version: int
    ratio: float
    status: ExperimentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExperimentRecordStatus) -> bool:
        match self.status:
            case ExperimentRecordStatus.REQUESTED:
                match next_:
                    case ExperimentRecordStatus.GRANTED:
                        return True
                return False
            case ExperimentRecordStatus.GRANTED:
                return next_ == ExperimentRecordStatus.REVOKED or next_ == ExperimentRecordStatus.EXPIRED
            case ExperimentRecordStatus.REVOKED:
                return next_ == ExperimentRecordStatus.EXPIRED
        return False

    def move_to(self, next_: ExperimentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'experiment record'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.version) + self.ratio, 2)

    def copy(self) -> ExperimentRecord:
        return ExperimentRecord(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            country=self.country,
            discount=self.discount,
            version=self.version,
            dataset_id=self.dataset_id,
            archived=self.archived,
            partition=self.partition,
            schema_version=self.schema_version,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_experiment_record(code: str, name: str) -> ExperimentRecord:
    """Starts a experiment record in status requested."""
    return ExperimentRecord(
        code=code,
        name=name,
        window_days=0,
        country="",
        discount=0.0,
        version=0,
        dataset_id="",
        archived=False,
        partition="",
        schema_version=0,
        ratio=0.0,
        status=ExperimentRecordStatus.REQUESTED,
    )


class ExperimentRecordRule(Protocol):
    """A rule a experiment record must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentRecord) -> list[str]: ...


@dataclass
class ExperimentRecordNameLengthRule:
    max_length: int

    def check(self, item: ExperimentRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentRecordArchivedGuardRule:
    limit: int

    def check(self, item: ExperimentRecord) -> list[str]:
        if item.archived and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while archived"]
        return []


@dataclass
class ExperimentRecordRequiredCodeRule:
    message: str

    def check(self, item: ExperimentRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentRecordVersionRangeRule:
    min: int
    max: int

    def check(self, item: ExperimentRecord) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentRecordDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentRecord) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ExperimentRecordCountryLengthRule:
    max_length: int

    def check(self, item: ExperimentRecord) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentRecordValidator:
    """Runs every rule of a experiment record."""

    rules: list[ExperimentRecordRule]

    def validate(self, item: ExperimentRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_record_validator() -> ExperimentRecordValidator:
    return ExperimentRecordValidator(
        rules=[ExperimentRecordNameLengthRule(max_length=120), ExperimentRecordArchivedGuardRule(limit=255), ExperimentRecordRequiredCodeRule(message="experiment record needs a value"), ExperimentRecordVersionRangeRule(min=64, max=255), ExperimentRecordDiscountRangeRule(min=6.7, max=513.6), ExperimentRecordCountryLengthRule(max_length=16)],
    )


class ExperimentRecordModifier(Protocol):
    """One step of the experiment record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentRecord, value: float) -> float: ...


@dataclass
class CountryExperimentRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ExperimentRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumExperimentRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExperimentRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentExperimentRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentRecordEngine:
    """Runs the experiment record steps in order and keeps a trace of each."""

    steps: list[ExperimentRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExperimentRecord) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExperimentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_experiment_record_engine() -> ExperimentRecordEngine:
    return ExperimentRecordEngine(
        steps=[CountryExperimentRecordAdjuster(factors={"retail": 1.3, "central": 0.81}), MinimumExperimentRecordAdjuster(minimum=33.6), PercentExperimentRecordAdjuster(percent=25.0)],
        trace=[],
        floor=1.9,
        ceiling=52634.3,
    )


@dataclass
class ExperimentRecordView:
    """How screens and exports show a experiment record."""

    code: str
    name: str
    window_days: str
    country_text: str
    discount_text: str
    version: str
    dataset_id: str
    archived: str
    partition: str
    schema_version_text: str
    ratio: str
    status_label: str


def to_experiment_record_view(item: ExperimentRecord) -> ExperimentRecordView:
    return ExperimentRecordView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 80),
        window_days=str(item.window_days),
        country_text=item.country,
        discount_text=format(item.discount, ".2f"),
        version=str(item.version),
        dataset_id=item.dataset_id,
        archived=f"{item.archived}",
        partition=item.partition,
        schema_version_text=str(item.schema_version),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_record_views(items: list[ExperimentRecord]) -> list[ExperimentRecordView]:
    views: list[ExperimentRecordView] = []
    for item in items:
        views.append(to_experiment_record_view(item))
    return views


def sum_experiment_record_view(view: ExperimentRecordView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_discount = float(view.discount_text)
    parsed_version = int(view.version)
    return float(parsed_window_days) + parsed_discount + float(parsed_version)


def experiment_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def experiment_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8701.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8701.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_experiment_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("experiment-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def experiment_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_default_experiment_rollups_for_record(items: list[DefaultExperimentRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_experiment_records_from_rollup(items: list[DefaultExperimentRollup]) -> list[ExperimentRecord]:
    out: list[ExperimentRecord] = []
    for item in items:
        derived = new_experiment_record(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_experiment_record(item: ExperimentRecord) -> str:
    return experiment_exception_bucket(item.projected_total())
