"""Check run claims: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class CheckRunClaimStatus(StrEnum):
    """Where a check run claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CheckRunClaim:
    """The record of a check run claim and its current status."""

    code: str
    label: str
    updated_at: int
    score: float
    owner_team: str
    approved: bool
    country: str
    feature_name: str
    category: str
    ends_at: int
    model_id: str
    status: CheckRunClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CheckRunClaimStatus) -> bool:
        match self.status:
            case CheckRunClaimStatus.OPEN:
                match next_:
                    case CheckRunClaimStatus.RESOLVED | CheckRunClaimStatus.ARCHIVED:
                        return True
                return False
            case CheckRunClaimStatus.IN_REVIEW:
                match next_:
                    case CheckRunClaimStatus.RESOLVED | CheckRunClaimStatus.REOPENED:
                        return True
                return False
            case CheckRunClaimStatus.RESOLVED:
                match next_:
                    case CheckRunClaimStatus.REOPENED | CheckRunClaimStatus.ARCHIVED:
                        return True
                return False
            case CheckRunClaimStatus.REOPENED:
                return next_ == CheckRunClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: CheckRunClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.updated_at) + float(self.ends_at), 2)

    def copy(self) -> CheckRunClaim:
        return CheckRunClaim(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            score=self.score,
            owner_team=self.owner_team,
            approved=self.approved,
            country=self.country,
            feature_name=self.feature_name,
            category=self.category,
            ends_at=self.ends_at,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_check_run_claim(code: str, label: str) -> CheckRunClaim:
    """Starts a check run claim in status open."""
    return CheckRunClaim(
        code=code,
        label=label,
        updated_at=0,
        score=0.0,
        owner_team="",
        approved=False,
        country="",
        feature_name="",
        category="",
        ends_at=0,
        model_id="",
        status=CheckRunClaimStatus.OPEN,
    )


class CheckRunClaimRule(Protocol):
    """A rule a check run claim must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunClaim) -> list[str]: ...


@dataclass
class CheckRunClaimOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CheckRunClaim) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunClaimCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunClaimEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunClaim) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class CheckRunClaimLabelLengthRule:
    max_length: int

    def check(self, item: CheckRunClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunClaimUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunClaim) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunClaimRequiredOwnerTeamRule:
    message: str

    def check(self, item: CheckRunClaim) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunClaimValidator:
    """Runs every rule of a check run claim."""

    rules: list[CheckRunClaimRule]

    def validate(self, item: CheckRunClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_claim_validator() -> CheckRunClaimValidator:
    return CheckRunClaimValidator(
        rules=[CheckRunClaimOwnerTeamLengthRule(max_length=32), CheckRunClaimCodePrefixRule(prefix="OPS"), CheckRunClaimEndsAtRangeRule(min=16, max=255), CheckRunClaimLabelLengthRule(max_length=3600), CheckRunClaimUpdatedAtRangeRule(min=120, max=255), CheckRunClaimRequiredOwnerTeamRule(message="check run claim needs a value")],
    )


class CheckRunClaimFactor(Protocol):
    """One step of the check run claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunClaim, value: float) -> float: ...


@dataclass
class MinimumCheckRunClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCheckRunClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCheckRunClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCheckRunClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCheckRunClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCheckRunClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CheckRunClaimEngine:
    """Runs the check run claim steps in order and keeps a trace of each."""

    steps: list[CheckRunClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CheckRunClaim) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[CheckRunClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_check_run_claim_engine(flags: Registry) -> CheckRunClaimEngine:
    return CheckRunClaimEngine(
        steps=[MinimumCheckRunClaimAdjuster(minimum=22.2), TieredCheckRunClaimAdjuster(bounds=[698.0, 3626.0, 8566.0], rates=[1.17, 1.16, 0.94]), RoundingCheckRunClaimAdjuster(step=0.5), PercentCheckRunClaimAdjuster(percent=11.5), FlaggedCheckRunClaimAdjuster(flags=flags, flag="check-run-claim-legacy", percent=4.3), CapCheckRunClaimAdjuster(cap=14629.0)],
        trace=[],
        floor=3.7,
        ceiling=31179.8,
    )


@dataclass
class CheckRunClaimView:
    """How screens and exports show a check run claim."""

    code: str
    label_text: str
    updated_at: str
    score: str
    owner_team: str
    approved: str
    country: str
    feature_name: str
    category_text: str
    ends_at: str
    model_id: str
    status_label: str


def to_check_run_claim_view(item: CheckRunClaim) -> CheckRunClaimView:
    return CheckRunClaimView(
        code=item.code,
        label_text=item.label,
        updated_at=str(item.updated_at),
        score=format(item.score, ".2f"),
        owner_team=item.owner_team,
        approved=f"{item.approved}",
        country=item.country,
        feature_name=truncate(item.feature_name, 120),
        category_text=item.category,
        ends_at=str(item.ends_at),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_check_run_claim_views(items: list[CheckRunClaim]) -> list[CheckRunClaimView]:
    views: list[CheckRunClaimView] = []
    for item in items:
        views.append(to_check_run_claim_view(item))
    return views


def sum_check_run_claim_view(view: CheckRunClaimView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_score = float(view.score)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_updated_at) + parsed_score + float(parsed_ends_at)


def normalize_check_run_claim_code(code: str) -> str:
    """Puts a check run claim code in its canonical CRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRC-"):
        return clean
    return f"CRC-{clean.replace(' ', '-')}"


def check_run_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def check_run_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
