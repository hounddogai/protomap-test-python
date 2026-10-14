"""Dead letter bundles: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.agreement.tiered_topic_claim import (
    TieredTopicClaim,
    classify_tiered_topic_claim,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DeadLetterBundleStatus(StrEnum):
    """Where a dead letter bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeadLetterBundle:
    """A dead letter bundle as the dead letter team keeps it."""

    code: str
    label: str
    updated_at: int
    expires_at: int
    approved: bool
    currency: str
    created_at: int
    status: DeadLetterBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterBundleStatus) -> bool:
        match self.status:
            case DeadLetterBundleStatus.IDLE:
                return next_ == DeadLetterBundleStatus.WARMING
            case DeadLetterBundleStatus.WARMING:
                return next_ == DeadLetterBundleStatus.STOPPED
            case DeadLetterBundleStatus.READY:
                match next_:
                    case DeadLetterBundleStatus.DRAINING | DeadLetterBundleStatus.STOPPED:
                        return True
                return False
            case DeadLetterBundleStatus.DRAINING:
                return next_ == DeadLetterBundleStatus.STOPPED
        return False

    def move_to(self, next_: DeadLetterBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.expires_at) * float(self.created_at), 2)

    def copy(self) -> DeadLetterBundle:
        return DeadLetterBundle(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            expires_at=self.expires_at,
            approved=self.approved,
            currency=self.currency,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_dead_letter_bundle(code: str, label: str) -> DeadLetterBundle:
    """Starts a dead letter bundle in status idle."""
    return DeadLetterBundle(
        code=code,
        label=label,
        updated_at=0,
        expires_at=0,
        approved=False,
        currency="",
        created_at=0,
        status=DeadLetterBundleStatus.IDLE,
    )


class DeadLetterBundleRule(Protocol):
    """A rule a dead letter bundle must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterBundle) -> list[str]: ...


@dataclass
class DeadLetterBundleCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterBundleRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeadLetterBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class DeadLetterBundleRequiredLabelRule:
    message: str

    def check(self, item: DeadLetterBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterBundleCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterBundleLabelLengthRule:
    max_length: int

    def check(self, item: DeadLetterBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterBundleValidator:
    """Runs every rule of a dead letter bundle."""

    rules: list[DeadLetterBundleRule]

    def validate(self, item: DeadLetterBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_bundle_validator() -> DeadLetterBundleValidator:
    return DeadLetterBundleValidator(
        rules=[DeadLetterBundleCodeLengthRule(max_length=64), DeadLetterBundleRequiredCodeRule(message="dead letter bundle needs this field"), DeadLetterBundleAllowedCodeRule(allowed=["primary"]), DeadLetterBundleRequiredLabelRule(message="dead letter bundle needs this field"), DeadLetterBundleCodePrefixRule(prefix="REF"), DeadLetterBundleLabelLengthRule(max_length=86400)],
    )


@dataclass
class DeadLetterBundleView:
    """How screens and exports show a dead letter bundle."""

    code_text: str
    label: str
    updated_at: str
    expires_at: str
    approved: str
    currency: str
    created_at_text: str
    status_label: str


def to_dead_letter_bundle_view(item: DeadLetterBundle) -> DeadLetterBundleView:
    return DeadLetterBundleView(
        code_text=item.code,
        label=truncate(item.label, 40),
        updated_at=str(item.updated_at),
        expires_at=str(item.expires_at),
        approved=f"{item.approved}",
        currency=item.currency,
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_bundle_views(items: list[DeadLetterBundle]) -> list[DeadLetterBundleView]:
    views: list[DeadLetterBundleView] = []
    for item in items:
        views.append(to_dead_letter_bundle_view(item))
    return views


def sum_dead_letter_bundle_view(view: DeadLetterBundleView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_expires_at = int(view.expires_at)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_updated_at) + float(parsed_expires_at) + float(parsed_created_at)


def dead_letter_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_dead_letter_bundle_code(code: str) -> str:
    """Puts a dead letter bundle code in its canonical DLB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLB-"):
        return clean
    return f"DLB-{clean.replace(' ', '-')}"


def summarize_tiered_topic_claims_for_bundle(items: list[TieredTopicClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_dead_letter_bundles_from_claim(items: list[TieredTopicClaim]) -> list[DeadLetterBundle]:
    out: list[DeadLetterBundle] = []
    for item in items:
        derived = new_dead_letter_bundle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_dead_letter_bundle(item: DeadLetterBundle) -> str:
    return classify_tiered_topic_claim(item.projected_volume())
