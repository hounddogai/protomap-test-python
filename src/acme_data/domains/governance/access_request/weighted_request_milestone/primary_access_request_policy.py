"""Primary access request policies: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryAccessRequestPolicyStatus(StrEnum):
    """Where a primary access request policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryAccessRequestPolicy:
    """One primary access request policy, with what the planners need to act on it."""

    code: str
    name: str
    dataset_id: str
    phone: str
    maximum: float
    accuracy: float
    job_id: str
    budget: float
    feature_name: str
    status: PrimaryAccessRequestPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAccessRequestPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAccessRequestPolicyStatus) -> bool:
        match self.status:
            case PrimaryAccessRequestPolicyStatus.CREATED:
                return next_ == PrimaryAccessRequestPolicyStatus.VALIDATED
            case PrimaryAccessRequestPolicyStatus.VALIDATED:
                return next_ == PrimaryAccessRequestPolicyStatus.PUBLISHED or next_ == PrimaryAccessRequestPolicyStatus.RETIRED
            case PrimaryAccessRequestPolicyStatus.PUBLISHED:
                match next_:
                    case PrimaryAccessRequestPolicyStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryAccessRequestPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary access request policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(self.maximum - self.budget, 2)

    def copy(self) -> PrimaryAccessRequestPolicy:
        return PrimaryAccessRequestPolicy(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            phone=self.phone,
            maximum=self.maximum,
            accuracy=self.accuracy,
            job_id=self.job_id,
            budget=self.budget,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_access_request_policy(code: str, name: str) -> PrimaryAccessRequestPolicy:
    """Starts a primary access request policy in status created."""
    return PrimaryAccessRequestPolicy(
        code=code,
        name=name,
        dataset_id="",
        phone="",
        maximum=0.0,
        accuracy=0.0,
        job_id="",
        budget=0.0,
        feature_name="",
        status=PrimaryAccessRequestPolicyStatus.CREATED,
    )


class PrimaryAccessRequestPolicyRule(Protocol):
    """A rule a primary access request policy must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAccessRequestPolicy) -> list[str]: ...


@dataclass
class PrimaryAccessRequestPolicyCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryAccessRequestPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAccessRequestPolicyCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryAccessRequestPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryAccessRequestPolicyRequiredPhoneRule:
    message: str

    def check(self, item: PrimaryAccessRequestPolicy) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryAccessRequestPolicyDatasetIdLengthRule:
    max_length: int

    def check(self, item: PrimaryAccessRequestPolicy) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAccessRequestPolicyAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryAccessRequestPolicy) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryAccessRequestPolicyMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryAccessRequestPolicy) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class PrimaryAccessRequestPolicyValidator:
    """Runs every rule of a primary access request policy."""

    rules: list[PrimaryAccessRequestPolicyRule]

    def validate(self, item: PrimaryAccessRequestPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAccessRequestPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAccessRequestPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_access_request_policy_validator() -> PrimaryAccessRequestPolicyValidator:
    return PrimaryAccessRequestPolicyValidator(
        rules=[PrimaryAccessRequestPolicyCodeLengthRule(max_length=120), PrimaryAccessRequestPolicyCodePrefixRule(prefix="X"), PrimaryAccessRequestPolicyRequiredPhoneRule(message="primary access request policy needs an entry"), PrimaryAccessRequestPolicyDatasetIdLengthRule(max_length=64), PrimaryAccessRequestPolicyAccuracyRangeRule(min=0.3, max=2313.4), PrimaryAccessRequestPolicyMaximumRangeRule(min=8.8, max=3320.7)],
    )


class PrimaryAccessRequestPolicyAdjuster(Protocol):
    """One step of the primary access request policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAccessRequestPolicy, value: float) -> float: ...


@dataclass
class TieredPrimaryAccessRequestPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryAccessRequestPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NamePrimaryAccessRequestPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryAccessRequestPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryAccessRequestPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryAccessRequestPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPrimaryAccessRequestPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryAccessRequestPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryAccessRequestPolicyEngine:
    """Runs the primary access request policy steps in order and keeps a trace of each."""

    steps: list[PrimaryAccessRequestPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryAccessRequestPolicy) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PrimaryAccessRequestPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_access_request_policy_engine() -> PrimaryAccessRequestPolicyEngine:
    return PrimaryAccessRequestPolicyEngine(
        steps=[TieredPrimaryAccessRequestPolicyAdjuster(bounds=[356.0, 2522.0, 6813.0, 8798.0], rates=[0.99, 1.09, 0.96, 0.95]), NamePrimaryAccessRequestPolicyAdjuster(factors={"retail": 0.96, "north": 1.24, "online": 1.06}), PercentPrimaryAccessRequestPolicyAdjuster(percent=20.3), MinimumPrimaryAccessRequestPolicyAdjuster(minimum=8.3)],
        trace=[],
        floor=3.0,
        ceiling=64160.8,
    )


@dataclass
class PrimaryAccessRequestPolicyView:
    """How screens and exports show a primary access request policy."""

    code_text: str
    name_text: str
    dataset_id: str
    phone: str
    maximum: str
    accuracy: str
    job_id: str
    budget: str
    feature_name_text: str
    status_label: str


def to_primary_access_request_policy_view(item: PrimaryAccessRequestPolicy) -> PrimaryAccessRequestPolicyView:
    return PrimaryAccessRequestPolicyView(
        code_text=item.code,
        name_text=item.name,
        dataset_id=truncate(item.dataset_id, 120),
        phone=item.phone,
        maximum=format(item.maximum, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        job_id=item.job_id,
        budget=format(item.budget, ".2f"),
        feature_name_text=truncate(item.feature_name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_primary_access_request_policy_views(
    items: list[PrimaryAccessRequestPolicy],
) -> list[PrimaryAccessRequestPolicyView]:
    views: list[PrimaryAccessRequestPolicyView] = []
    for item in items:
        views.append(to_primary_access_request_policy_view(item))
    return views


def sum_primary_access_request_policy_view(view: PrimaryAccessRequestPolicyView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_accuracy = float(view.accuracy)
    parsed_budget = float(view.budget)
    return parsed_maximum + parsed_accuracy + parsed_budget


@dataclass
class PrimaryAccessRequestPolicyReport:
    """Totals of primary access request policies by name."""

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


def build_primary_access_request_policy_report(
    title: str,
    items: list[PrimaryAccessRequestPolicy],
    clock: Clock,
) -> PrimaryAccessRequestPolicyReport:
    groups: dict[str, list[PrimaryAccessRequestPolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryAccessRequestPolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return PrimaryAccessRequestPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_primary_access_request_policy_code(code: str) -> str:
    """Puts a primary access request policy code in its canonical PARP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PARP-"):
        return clean
    return f"PARP-{clean.replace(' ', '-')}"


def classify_primary_access_request_policy(score: float) -> str:
    """Names the band a primary access request policy score falls in."""
    if score < 58.9:
        return "low"
    if score < 89.2:
        return "elevated"
    return "minimal"


def merge_primary_access_request_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
