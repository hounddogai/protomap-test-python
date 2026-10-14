"""Manual backfill agreements: the record, its validation rules, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class ManualBackfillAgreementStatus(StrEnum):
    """Where a manual backfill agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualBackfillAgreement:
    """One manual backfill agreement, with what the planners need to act on it."""

    code: str
    title: str
    weight: float
    window_days: int
    watermark: int
    updated_at: int
    owner_team: str
    feature_name: str
    capacity: int
    cost: float
    status: ManualBackfillAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBackfillAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualBackfillAgreementStatus) -> bool:
        match self.status:
            case ManualBackfillAgreementStatus.IDLE:
                return next_ == ManualBackfillAgreementStatus.DRAINING
            case ManualBackfillAgreementStatus.WARMING:
                match next_:
                    case ManualBackfillAgreementStatus.DRAINING:
                        return True
                return False
            case ManualBackfillAgreementStatus.READY:
                match next_:
                    case ManualBackfillAgreementStatus.DRAINING | ManualBackfillAgreementStatus.STOPPED:
                        return True
                return False
            case ManualBackfillAgreementStatus.DRAINING:
                match next_:
                    case ManualBackfillAgreementStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualBackfillAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual backfill agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'manual backfill agreement'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.capacity) + float(self.watermark), 2)

    def copy(self) -> ManualBackfillAgreement:
        return ManualBackfillAgreement(
            code=self.code,
            title=self.title,
            weight=self.weight,
            window_days=self.window_days,
            watermark=self.watermark,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            feature_name=self.feature_name,
            capacity=self.capacity,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_manual_backfill_agreement(code: str, title: str) -> ManualBackfillAgreement:
    """Starts a manual backfill agreement in status idle."""
    return ManualBackfillAgreement(
        code=code,
        title=title,
        weight=0.0,
        window_days=0,
        watermark=0,
        updated_at=0,
        owner_team="",
        feature_name="",
        capacity=0,
        cost=0.0,
        status=ManualBackfillAgreementStatus.IDLE,
    )


class ManualBackfillAgreementRule(Protocol):
    """A rule a manual backfill agreement must pass. Check returns its problems, or none."""

    def check(self, item: ManualBackfillAgreement) -> list[str]: ...


@dataclass
class ManualBackfillAgreementWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ManualBackfillAgreement) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class ManualBackfillAgreementTitleLengthRule:
    max_length: int

    def check(self, item: ManualBackfillAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualBackfillAgreementUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualBackfillAgreement) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualBackfillAgreementRequiredOwnerTeamRule:
    message: str

    def check(self, item: ManualBackfillAgreement) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualBackfillAgreementValidator:
    """Runs every rule of a manual backfill agreement."""

    rules: list[ManualBackfillAgreementRule]

    def validate(self, item: ManualBackfillAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualBackfillAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBackfillAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_backfill_agreement_validator() -> ManualBackfillAgreementValidator:
    return ManualBackfillAgreementValidator(
        rules=[ManualBackfillAgreementWatermarkRangeRule(min=64, max=64), ManualBackfillAgreementTitleLengthRule(max_length=64), ManualBackfillAgreementUpdatedAtRangeRule(min=80, max=86400), ManualBackfillAgreementRequiredOwnerTeamRule(message="manual backfill agreement needs an entry")],
    )


def classify_manual_backfill_agreement(score: float) -> str:
    """Names the band a manual backfill agreement score falls in."""
    if score < 24.5:
        return "high"
    if score < 77.2:
        return "medium"
    return "elevated"


def normalize_manual_backfill_agreement_code(code: str) -> str:
    """Puts a manual backfill agreement code in its canonical MBA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MBA-"):
        return clean
    return f"MBA-{clean.replace(' ', '-')}"
