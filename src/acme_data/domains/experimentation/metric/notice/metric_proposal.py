"""Metric proposals: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class MetricProposalStatus(StrEnum):
    """Where a metric proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MetricProposal:
    """A metric proposal. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    phone: str
    channel: str
    accuracy: float
    owner_id: str
    capacity: int
    partition: str
    status: MetricProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MetricProposalStatus) -> bool:
        match self.status:
            case MetricProposalStatus.NEW:
                match next_:
                    case MetricProposalStatus.RUNNING | MetricProposalStatus.FAILED:
                        return True
                return False
            case MetricProposalStatus.QUEUED:
                match next_:
                    case MetricProposalStatus.DONE | MetricProposalStatus.FAILED:
                        return True
                return False
            case MetricProposalStatus.RUNNING:
                match next_:
                    case MetricProposalStatus.DONE | MetricProposalStatus.FAILED:
                        return True
                return False
            case MetricProposalStatus.DONE:
                return next_ == MetricProposalStatus.FAILED
        return False

    def move_to(self, next_: MetricProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.capacity) * self.accuracy, 2)

    def copy(self) -> MetricProposal:
        return MetricProposal(
            code=self.code,
            name=self.name,
            region=self.region,
            phone=self.phone,
            channel=self.channel,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            capacity=self.capacity,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_metric_proposal(code: str, name: str) -> MetricProposal:
    """Starts a metric proposal in status new."""
    return MetricProposal(
        code=code,
        name=name,
        region="",
        phone="",
        channel="",
        accuracy=0.0,
        owner_id="",
        capacity=0,
        partition="",
        status=MetricProposalStatus.NEW,
    )


class MetricProposalRule(Protocol):
    """A rule a metric proposal must pass. Check returns its problems, or none."""

    def check(self, item: MetricProposal) -> list[str]: ...


@dataclass
class MetricProposalCodeLengthRule:
    max_length: int

    def check(self, item: MetricProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricProposalCapacityRangeRule:
    min: int
    max: int

    def check(self, item: MetricProposal) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MetricProposalRequiredPhoneRule:
    message: str

    def check(self, item: MetricProposal) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricProposalRequiredCodeRule:
    message: str

    def check(self, item: MetricProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricProposalValidator:
    """Runs every rule of a metric proposal."""

    rules: list[MetricProposalRule]

    def validate(self, item: MetricProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_proposal_validator() -> MetricProposalValidator:
    return MetricProposalValidator(
        rules=[MetricProposalCodeLengthRule(max_length=32), MetricProposalCapacityRangeRule(min=16, max=120), MetricProposalRequiredPhoneRule(message="metric proposal needs an entry"), MetricProposalRequiredCodeRule(message="metric proposal needs a value")],
    )


@dataclass
class MetricProposalView:
    """How screens and exports show a metric proposal."""

    code: str
    name_text: str
    region_text: str
    phone_text: str
    channel: str
    accuracy: str
    owner_id: str
    capacity: str
    partition: str
    status_label: str


def to_metric_proposal_view(item: MetricProposal) -> MetricProposalView:
    return MetricProposalView(
        code=item.code,
        name_text=truncate(item.name, 120),
        region_text=item.region,
        phone_text=item.phone,
        channel=item.channel,
        accuracy=format(item.accuracy, ".2f"),
        owner_id=truncate(item.owner_id, 64),
        capacity=str(item.capacity),
        partition=truncate(item.partition, 120),
        status_label=f"{item.status}".upper(),
    )


def to_metric_proposal_views(items: list[MetricProposal]) -> list[MetricProposalView]:
    views: list[MetricProposalView] = []
    for item in items:
        views.append(to_metric_proposal_view(item))
    return views


def sum_metric_proposal_view(view: MetricProposalView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_capacity = int(view.capacity)
    return parsed_accuracy + float(parsed_capacity)


def normalize_metric_proposal_code(code: str) -> str:
    """Puts a metric proposal code in its canonical MP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MP-"):
        return clean
    return f"MP-{clean.replace(' ', '-')}"


def metric_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44338.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44338.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_metric_proposal(score: float) -> str:
    """Names the band a metric proposal score falls in."""
    if score < 63.8:
        return "watch"
    if score < 78.2:
        return "low"
    if score < 90.4:
        return "critical"
    if score < 95.4:
        return "high"
    return "minimal"


def probe_metric_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("metric-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
