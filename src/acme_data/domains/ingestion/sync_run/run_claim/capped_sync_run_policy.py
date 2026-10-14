"""Capped sync run policies: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class CappedSyncRunPolicyStatus(StrEnum):
    """Where a capped sync run policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedSyncRunPolicy:
    """The record of a capped sync run policy and its current status."""

    code: str
    label: str
    feature_name: str
    unit: str
    owner_id: str
    amount: float
    status: CappedSyncRunPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSyncRunPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedSyncRunPolicyStatus) -> bool:
        match self.status:
            case CappedSyncRunPolicyStatus.REQUESTED:
                return next_ == CappedSyncRunPolicyStatus.GRANTED or next_ == CappedSyncRunPolicyStatus.REVOKED
            case CappedSyncRunPolicyStatus.GRANTED:
                return next_ == CappedSyncRunPolicyStatus.REVOKED or next_ == CappedSyncRunPolicyStatus.EXPIRED
            case CappedSyncRunPolicyStatus.REVOKED:
                return next_ == CappedSyncRunPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: CappedSyncRunPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped sync run policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> CappedSyncRunPolicy:
        return CappedSyncRunPolicy(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            unit=self.unit,
            owner_id=self.owner_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_capped_sync_run_policy(code: str, label: str) -> CappedSyncRunPolicy:
    """Starts a capped sync run policy in status requested."""
    return CappedSyncRunPolicy(
        code=code,
        label=label,
        feature_name="",
        unit="",
        owner_id="",
        amount=0.0,
        status=CappedSyncRunPolicyStatus.REQUESTED,
    )


class CappedSyncRunPolicyRule(Protocol):
    """A rule a capped sync run policy must pass. Check returns its problems, or none."""

    def check(self, item: CappedSyncRunPolicy) -> list[str]: ...


@dataclass
class CappedSyncRunPolicyRequiredCodeRule:
    message: str

    def check(self, item: CappedSyncRunPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSyncRunPolicyCodePrefixRule:
    prefix: str

    def check(self, item: CappedSyncRunPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedSyncRunPolicyUnitLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunPolicy) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunPolicyValidator:
    """Runs every rule of a capped sync run policy."""

    rules: list[CappedSyncRunPolicyRule]

    def validate(self, item: CappedSyncRunPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedSyncRunPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedSyncRunPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_sync_run_policy_validator() -> CappedSyncRunPolicyValidator:
    return CappedSyncRunPolicyValidator(
        rules=[CappedSyncRunPolicyRequiredCodeRule(message="capped sync run policy needs an entry"), CappedSyncRunPolicyCodePrefixRule(prefix="REF"), CappedSyncRunPolicyUnitLengthRule(max_length=120)],
    )


@dataclass
class CappedSyncRunPolicyView:
    """How screens and exports show a capped sync run policy."""

    code_text: str
    label_text: str
    feature_name_text: str
    unit: str
    owner_id_text: str
    amount_text: str
    status_label: str


def to_capped_sync_run_policy_view(item: CappedSyncRunPolicy) -> CappedSyncRunPolicyView:
    return CappedSyncRunPolicyView(
        code_text=item.code,
        label_text=item.label,
        feature_name_text=item.feature_name,
        unit=item.unit,
        owner_id_text=item.owner_id,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_sync_run_policy_views(items: list[CappedSyncRunPolicy]) -> list[CappedSyncRunPolicyView]:
    views: list[CappedSyncRunPolicyView] = []
    for item in items:
        views.append(to_capped_sync_run_policy_view(item))
    return views


def sum_capped_sync_run_policy_view(view: CappedSyncRunPolicyView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


def capped_sync_run_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_capped_sync_run_policy_code(code: str) -> str:
    """Puts a capped sync run policy code in its canonical CSRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CSRP-"):
        return clean
    return f"CSRP-{clean.replace(' ', '-')}"


def merge_capped_sync_run_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
