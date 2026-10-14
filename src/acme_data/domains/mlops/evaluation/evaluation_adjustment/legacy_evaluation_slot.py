"""Legacy evaluation slots: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_summary.strict_deployment_ledger import StrictDeploymentLedger
from acme_data.domains.mlops.deployment.deployment_summary.strict_deployment_summary import (
    classify_strict_deployment_summary,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LegacyEvaluationSlotStatus(StrEnum):
    """Where a legacy evaluation slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyEvaluationSlot:
    """A legacy evaluation slot. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    owner_team: str
    ends_at: int
    external_ref: str
    reviewer: str
    status: LegacyEvaluationSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyEvaluationSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyEvaluationSlotStatus) -> bool:
        match self.status:
            case LegacyEvaluationSlotStatus.DRAFT:
                return next_ == LegacyEvaluationSlotStatus.ACTIVE
            case LegacyEvaluationSlotStatus.PENDING:
                match next_:
                    case LegacyEvaluationSlotStatus.SUSPENDED:
                        return True
                return False
            case LegacyEvaluationSlotStatus.ACTIVE:
                match next_:
                    case LegacyEvaluationSlotStatus.SUSPENDED | LegacyEvaluationSlotStatus.CLOSED:
                        return True
                return False
            case LegacyEvaluationSlotStatus.SUSPENDED:
                match next_:
                    case LegacyEvaluationSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyEvaluationSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy evaluation slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_value(self) -> float:
        return round(float(self.ends_at) + float(self.expires_at), 2)

    def copy(self) -> LegacyEvaluationSlot:
        return LegacyEvaluationSlot(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            owner_team=self.owner_team,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_evaluation_slot(code: str, name: str) -> LegacyEvaluationSlot:
    """Starts a legacy evaluation slot in status draft."""
    return LegacyEvaluationSlot(
        code=code,
        name=name,
        expires_at=0,
        owner_team="",
        ends_at=0,
        external_ref="",
        reviewer="",
        status=LegacyEvaluationSlotStatus.DRAFT,
    )


class LegacyEvaluationSlotRule(Protocol):
    """A rule a legacy evaluation slot must pass. Check returns its problems, or none."""

    def check(self, item: LegacyEvaluationSlot) -> list[str]: ...


@dataclass
class LegacyEvaluationSlotEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyEvaluationSlot) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyEvaluationSlotOwnerTeamLengthRule:
    max_length: int

    def check(self, item: LegacyEvaluationSlot) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyEvaluationSlotRequiredNameRule:
    message: str

    def check(self, item: LegacyEvaluationSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyEvaluationSlotRequiredExternalRefRule:
    message: str

    def check(self, item: LegacyEvaluationSlot) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyEvaluationSlotValidator:
    """Runs every rule of a legacy evaluation slot."""

    rules: list[LegacyEvaluationSlotRule]

    def validate(self, item: LegacyEvaluationSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyEvaluationSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyEvaluationSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_evaluation_slot_validator() -> LegacyEvaluationSlotValidator:
    return LegacyEvaluationSlotValidator(
        rules=[LegacyEvaluationSlotEndsAtRangeRule(min=16, max=120), LegacyEvaluationSlotOwnerTeamLengthRule(max_length=64), LegacyEvaluationSlotRequiredNameRule(message="legacy evaluation slot needs a value"), LegacyEvaluationSlotRequiredExternalRefRule(message="legacy evaluation slot needs this field")],
    )


@dataclass
class LegacyEvaluationSlotView:
    """How screens and exports show a legacy evaluation slot."""

    code: str
    name: str
    expires_at: str
    owner_team: str
    ends_at: str
    external_ref_text: str
    reviewer: str
    status_label: str


def to_legacy_evaluation_slot_view(item: LegacyEvaluationSlot) -> LegacyEvaluationSlotView:
    return LegacyEvaluationSlotView(
        code=item.code,
        name=item.name,
        expires_at=str(item.expires_at),
        owner_team=item.owner_team,
        ends_at=str(item.ends_at),
        external_ref_text=truncate(item.external_ref, 64),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_evaluation_slot_views(items: list[LegacyEvaluationSlot]) -> list[LegacyEvaluationSlotView]:
    views: list[LegacyEvaluationSlotView] = []
    for item in items:
        views.append(to_legacy_evaluation_slot_view(item))
    return views


def sum_legacy_evaluation_slot_view(view: LegacyEvaluationSlotView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_expires_at) + float(parsed_ends_at)


def merge_legacy_evaluation_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_evaluation_slot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_strict_deployment_ledgers_for_slot(items: list[StrictDeploymentLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_legacy_evaluation_slots_from_ledger(items: list[StrictDeploymentLedger]) -> list[LegacyEvaluationSlot]:
    out: list[LegacyEvaluationSlot] = []
    for item in items:
        derived = new_legacy_evaluation_slot(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_legacy_evaluation_slot(item: LegacyEvaluationSlot) -> str:
    return classify_strict_deployment_summary(item.net_value())
