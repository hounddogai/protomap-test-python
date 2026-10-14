"""Tiered profile batches: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredProfileBatchStatus(StrEnum):
    """Where a tiered profile batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredProfileBatch:
    """A tiered profile batch as the profile team keeps it."""

    code: str
    label: str
    visible: bool
    locale: str
    attempts: int
    version: int
    segment: str
    status: TieredProfileBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredProfileBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredProfileBatchStatus) -> bool:
        match self.status:
            case TieredProfileBatchStatus.PROPOSED:
                return next_ == TieredProfileBatchStatus.APPROVED or next_ == TieredProfileBatchStatus.WITHDRAWN
            case TieredProfileBatchStatus.APPROVED:
                return next_ == TieredProfileBatchStatus.REJECTED
            case TieredProfileBatchStatus.REJECTED:
                return next_ == TieredProfileBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredProfileBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered profile batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(float(self.version) - float(self.attempts), 2)

    def copy(self) -> TieredProfileBatch:
        return TieredProfileBatch(
            code=self.code,
            label=self.label,
            visible=self.visible,
            locale=self.locale,
            attempts=self.attempts,
            version=self.version,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_profile_batch(code: str, label: str) -> TieredProfileBatch:
    """Starts a tiered profile batch in status proposed."""
    return TieredProfileBatch(
        code=code,
        label=label,
        visible=False,
        locale="",
        attempts=0,
        version=0,
        segment="",
        status=TieredProfileBatchStatus.PROPOSED,
    )


class TieredProfileBatchRule(Protocol):
    """A rule a tiered profile batch must pass. Check returns its problems, or none."""

    def check(self, item: TieredProfileBatch) -> list[str]: ...


@dataclass
class TieredProfileBatchLabelLengthRule:
    max_length: int

    def check(self, item: TieredProfileBatch) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredProfileBatchAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: TieredProfileBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is above maximum"]
        return []


@dataclass
class TieredProfileBatchCodeLengthRule:
    max_length: int

    def check(self, item: TieredProfileBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredProfileBatchSegmentLengthRule:
    max_length: int

    def check(self, item: TieredProfileBatch) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredProfileBatchValidator:
    """Runs every rule of a tiered profile batch."""

    rules: list[TieredProfileBatchRule]

    def validate(self, item: TieredProfileBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredProfileBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredProfileBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_profile_batch_validator() -> TieredProfileBatchValidator:
    return TieredProfileBatchValidator(
        rules=[TieredProfileBatchLabelLengthRule(max_length=120), TieredProfileBatchAllowedLocaleRule(allowed=["strict"]), TieredProfileBatchCodeLengthRule(max_length=64), TieredProfileBatchSegmentLengthRule(max_length=80)],
    )


@dataclass
class TieredProfileBatchView:
    """How screens and exports show a tiered profile batch."""

    code: str
    label: str
    visible: str
    locale_text: str
    attempts: str
    version: str
    segment_text: str
    status_label: str


def to_tiered_profile_batch_view(item: TieredProfileBatch) -> TieredProfileBatchView:
    return TieredProfileBatchView(
        code=item.code,
        label=item.label,
        visible=f"{item.visible}",
        locale_text=truncate(item.locale, 120),
        attempts=str(item.attempts),
        version=str(item.version),
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_profile_batch_views(items: list[TieredProfileBatch]) -> list[TieredProfileBatchView]:
    views: list[TieredProfileBatchView] = []
    for item in items:
        views.append(to_tiered_profile_batch_view(item))
    return views


def sum_tiered_profile_batch_view(view: TieredProfileBatchView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_version = int(view.version)
    return float(parsed_attempts) + float(parsed_version)


def normalize_tiered_profile_batch_code(code: str) -> str:
    """Puts a tiered profile batch code in its canonical TPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPB-"):
        return clean
    return f"TPB-{clean.replace(' ', '-')}"


def probe_tiered_profile_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-profile-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
