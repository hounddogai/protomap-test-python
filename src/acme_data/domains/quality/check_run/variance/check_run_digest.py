"""Check run digests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CheckRunDigestStatus(StrEnum):
    """Where a check run digest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CheckRunDigest:
    """The record of a check run digest and its current status."""

    code: str
    label: str
    archived: bool
    description: str
    batch_size: int
    budget: float
    status: CheckRunDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunDigestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunDigestStatus) -> bool:
        match self.status:
            case CheckRunDigestStatus.REQUESTED:
                match next_:
                    case CheckRunDigestStatus.REVOKED | CheckRunDigestStatus.EXPIRED:
                        return True
                return False
            case CheckRunDigestStatus.GRANTED:
                match next_:
                    case CheckRunDigestStatus.REVOKED | CheckRunDigestStatus.EXPIRED:
                        return True
                return False
            case CheckRunDigestStatus.REVOKED:
                match next_:
                    case CheckRunDigestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'check run digest'} {self.code}"

    def net_value(self) -> float:
        return round(self.budget - float(self.batch_size), 2)

    def copy(self) -> CheckRunDigest:
        return CheckRunDigest(
            code=self.code,
            label=self.label,
            archived=self.archived,
            description=self.description,
            batch_size=self.batch_size,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_check_run_digest(code: str, label: str) -> CheckRunDigest:
    """Starts a check run digest in status requested."""
    return CheckRunDigest(
        code=code,
        label=label,
        archived=False,
        description="",
        batch_size=0,
        budget=0.0,
        status=CheckRunDigestStatus.REQUESTED,
    )


class CheckRunDigestRule(Protocol):
    """A rule a check run digest must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunDigest) -> list[str]: ...


@dataclass
class CheckRunDigestRequiredDescriptionRule:
    message: str

    def check(self, item: CheckRunDigest) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunDigestRequiredCodeRule:
    message: str

    def check(self, item: CheckRunDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunDigestDescriptionLengthRule:
    max_length: int

    def check(self, item: CheckRunDigest) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunDigestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunDigest) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunDigestArchivedGuardRule:
    limit: int

    def check(self, item: CheckRunDigest) -> list[str]:
        if item.archived and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while archived"]
        return []


@dataclass
class CheckRunDigestCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunDigestValidator:
    """Runs every rule of a check run digest."""

    rules: list[CheckRunDigestRule]

    def validate(self, item: CheckRunDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_digest_validator() -> CheckRunDigestValidator:
    return CheckRunDigestValidator(
        rules=[CheckRunDigestRequiredDescriptionRule(message="check run digest needs this field"), CheckRunDigestRequiredCodeRule(message="check run digest needs a value"), CheckRunDigestDescriptionLengthRule(max_length=120), CheckRunDigestBudgetRangeRule(min=3.2, max=3147.1), CheckRunDigestArchivedGuardRule(limit=64), CheckRunDigestCodeLengthRule(max_length=1000)],
    )


class CheckRunDigestModifier(Protocol):
    """One step of the check run digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunDigest, value: float) -> float: ...


@dataclass
class LabelCheckRunDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CheckRunDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCheckRunDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCheckRunDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCheckRunDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CheckRunDigestEngine:
    """Runs the check run digest steps in order and keeps a trace of each."""

    steps: list[CheckRunDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunDigest) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_digest_engine() -> CheckRunDigestEngine:
    return CheckRunDigestEngine(
        steps=[LabelCheckRunDigestAdjuster(factors={"east": 1.26}), RoundingCheckRunDigestAdjuster(step=5.0), CapCheckRunDigestAdjuster(cap=33751.0), TieredCheckRunDigestAdjuster(bounds=[738.0, 5319.0, 7337.0], rates=[1.06, 0.8, 1.18])],
        trace=[],
        floor=4.1,
        ceiling=99522.3,
    )


@dataclass
class CheckRunDigestView:
    """How screens and exports show a check run digest."""

    code: str
    label: str
    archived: str
    description: str
    batch_size: str
    budget: str
    status_label: str


def to_check_run_digest_view(item: CheckRunDigest) -> CheckRunDigestView:
    return CheckRunDigestView(
        code=item.code,
        label=item.label,
        archived=f"{item.archived}",
        description=item.description,
        batch_size=str(item.batch_size),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_digest_views(items: list[CheckRunDigest]) -> list[CheckRunDigestView]:
    views: list[CheckRunDigestView] = []
    for item in items:
        views.append(to_check_run_digest_view(item))
    return views


def sum_check_run_digest_view(view: CheckRunDigestView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_budget = float(view.budget)
    return float(parsed_batch_size) + parsed_budget


def check_run_digest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_check_run_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_check_run_digest(score: float) -> str:
    """Names the band a check run digest score falls in."""
    if score < 25.0:
        return "medium"
    if score < 74.2:
        return "watch"
    if score < 82.0:
        return "critical"
    return "minimal"


def normalize_check_run_digest_code(code: str) -> str:
    """Puts a check run digest code in its canonical CRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRD-"):
        return clean
    return f"CRD-{clean.replace(' ', '-')}"
