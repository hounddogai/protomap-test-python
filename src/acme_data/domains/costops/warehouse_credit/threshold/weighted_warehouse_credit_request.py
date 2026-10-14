"""Weighted warehouse credit requests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class WeightedWarehouseCreditRequestStatus(StrEnum):
    """Where a weighted warehouse credit request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedWarehouseCreditRequest:
    """One weighted warehouse credit request, with what the planners need to act on it."""

    code: str
    title: str
    bytes_scanned: int
    job_id: str
    retries: int
    ends_at: int
    summary: str
    status: WeightedWarehouseCreditRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedWarehouseCreditRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedWarehouseCreditRequestStatus) -> bool:
        match self.status:
            case WeightedWarehouseCreditRequestStatus.PROPOSED:
                return next_ == WeightedWarehouseCreditRequestStatus.APPROVED or next_ == WeightedWarehouseCreditRequestStatus.REJECTED
            case WeightedWarehouseCreditRequestStatus.APPROVED:
                return next_ == WeightedWarehouseCreditRequestStatus.REJECTED
            case WeightedWarehouseCreditRequestStatus.REJECTED:
                match next_:
                    case WeightedWarehouseCreditRequestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedWarehouseCreditRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted warehouse credit request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted warehouse credit request'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.bytes_scanned) - float(self.retries), 2)

    def copy(self) -> WeightedWarehouseCreditRequest:
        return WeightedWarehouseCreditRequest(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            job_id=self.job_id,
            retries=self.retries,
            ends_at=self.ends_at,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_warehouse_credit_request(code: str, title: str) -> WeightedWarehouseCreditRequest:
    """Starts a weighted warehouse credit request in status proposed."""
    return WeightedWarehouseCreditRequest(
        code=code,
        title=title,
        bytes_scanned=0,
        job_id="",
        retries=0,
        ends_at=0,
        summary="",
        status=WeightedWarehouseCreditRequestStatus.PROPOSED,
    )


class WeightedWarehouseCreditRequestRule(Protocol):
    """A rule a weighted warehouse credit request must pass. Check returns its problems, or none."""

    def check(self, item: WeightedWarehouseCreditRequest) -> list[str]: ...


@dataclass
class WeightedWarehouseCreditRequestEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedWarehouseCreditRequest) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class WeightedWarehouseCreditRequestRequiredTitleRule:
    message: str

    def check(self, item: WeightedWarehouseCreditRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedWarehouseCreditRequestCodeLengthRule:
    max_length: int

    def check(self, item: WeightedWarehouseCreditRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedWarehouseCreditRequestBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: WeightedWarehouseCreditRequest) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class WeightedWarehouseCreditRequestSummaryLengthRule:
    max_length: int

    def check(self, item: WeightedWarehouseCreditRequest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedWarehouseCreditRequestRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedWarehouseCreditRequest) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class WeightedWarehouseCreditRequestValidator:
    """Runs every rule of a weighted warehouse credit request."""

    rules: list[WeightedWarehouseCreditRequestRule]

    def validate(self, item: WeightedWarehouseCreditRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedWarehouseCreditRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedWarehouseCreditRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_warehouse_credit_request_validator() -> WeightedWarehouseCreditRequestValidator:
    return WeightedWarehouseCreditRequestValidator(
        rules=[WeightedWarehouseCreditRequestEndsAtRangeRule(min=16, max=120), WeightedWarehouseCreditRequestRequiredTitleRule(message="weighted warehouse credit request needs a value"), WeightedWarehouseCreditRequestCodeLengthRule(max_length=255), WeightedWarehouseCreditRequestBytesScannedRangeRule(min=16, max=120), WeightedWarehouseCreditRequestSummaryLengthRule(max_length=3600), WeightedWarehouseCreditRequestRetriesRangeRule(min=80, max=255)],
    )


class WeightedWarehouseCreditRequestFactor(Protocol):
    """One step of the weighted warehouse credit request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedWarehouseCreditRequest, value: float) -> float: ...


@dataclass
class RoundingWeightedWarehouseCreditRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedWarehouseCreditRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredWeightedWarehouseCreditRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedWarehouseCreditRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentWeightedWarehouseCreditRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedWarehouseCreditRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedWarehouseCreditRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedWarehouseCreditRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWeightedWarehouseCreditRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedWarehouseCreditRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedWarehouseCreditRequestEngine:
    """Runs the weighted warehouse credit request steps in order and keeps a trace of each."""

    steps: list[WeightedWarehouseCreditRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedWarehouseCreditRequest) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[WeightedWarehouseCreditRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_warehouse_credit_request_engine() -> WeightedWarehouseCreditRequestEngine:
    return WeightedWarehouseCreditRequestEngine(
        steps=[RoundingWeightedWarehouseCreditRequestAdjuster(step=0.05), TieredWeightedWarehouseCreditRequestAdjuster(bounds=[1464.0, 2706.0, 3558.0], rates=[1.08, 1.05, 0.85]), PercentWeightedWarehouseCreditRequestAdjuster(percent=19.0), MinimumWeightedWarehouseCreditRequestAdjuster(minimum=1.0), CapWeightedWarehouseCreditRequestAdjuster(cap=7605.0)],
        trace=[],
        floor=2.5,
        ceiling=90947.8,
    )


def classify_weighted_warehouse_credit_request(score: float) -> str:
    """Names the band a weighted warehouse credit request score falls in."""
    if score < 16.9:
        return "medium"
    if score < 60.6:
        return "critical"
    if score < 67.9:
        return "watch"
    return "high"


def normalize_weighted_warehouse_credit_request_code(code: str) -> str:
    """Puts a weighted warehouse credit request code in its canonical WWCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WWCR-"):
        return clean
    return f"WWCR-{clean.replace(' ', '-')}"
