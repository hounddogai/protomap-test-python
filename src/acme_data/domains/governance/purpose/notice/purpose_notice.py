"""Purpose notices: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class PurposeNoticeStatus(StrEnum):
    """Where a purpose notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PurposeNotice:
    """A purpose notice. Its code is unique within a tenant."""

    code: str
    name: str
    discount: float
    retries: int
    partition: str
    starts_at: int
    label: str
    maximum: float
    ends_at: int
    unit: str
    status: PurposeNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PurposeNoticeStatus) -> bool:
        match self.status:
            case PurposeNoticeStatus.IDLE:
                return next_ == PurposeNoticeStatus.READY
            case PurposeNoticeStatus.WARMING:
                match next_:
                    case PurposeNoticeStatus.STOPPED:
                        return True
                return False
            case PurposeNoticeStatus.READY:
                return next_ == PurposeNoticeStatus.DRAINING
            case PurposeNoticeStatus.DRAINING:
                match next_:
                    case PurposeNoticeStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_value(self) -> float:
        return round(float(self.starts_at) - self.discount, 2)

    def copy(self) -> PurposeNotice:
        return PurposeNotice(
            code=self.code,
            name=self.name,
            discount=self.discount,
            retries=self.retries,
            partition=self.partition,
            starts_at=self.starts_at,
            label=self.label,
            maximum=self.maximum,
            ends_at=self.ends_at,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_purpose_notice(code: str, name: str) -> PurposeNotice:
    """Starts a purpose notice in status idle."""
    return PurposeNotice(
        code=code,
        name=name,
        discount=0.0,
        retries=0,
        partition="",
        starts_at=0,
        label="",
        maximum=0.0,
        ends_at=0,
        unit="",
        status=PurposeNoticeStatus.IDLE,
    )


class PurposeNoticeRule(Protocol):
    """A rule a purpose notice must pass. Check returns its problems, or none."""

    def check(self, item: PurposeNotice) -> list[str]: ...


@dataclass
class PurposeNoticeCodeLengthRule:
    max_length: int

    def check(self, item: PurposeNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeNoticeLabelLengthRule:
    max_length: int

    def check(self, item: PurposeNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PurposeNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class PurposeNoticeNameLengthRule:
    max_length: int

    def check(self, item: PurposeNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeNoticeValidator:
    """Runs every rule of a purpose notice."""

    rules: list[PurposeNoticeRule]

    def validate(self, item: PurposeNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_notice_validator() -> PurposeNoticeValidator:
    return PurposeNoticeValidator(
        rules=[PurposeNoticeCodeLengthRule(max_length=86400), PurposeNoticeLabelLengthRule(max_length=32), PurposeNoticeAllowedCodeRule(allowed=[]), PurposeNoticeNameLengthRule(max_length=1000)],
    )


@dataclass
class PurposeNoticeView:
    """How screens and exports show a purpose notice."""

    code_text: str
    name_text: str
    discount: str
    retries_text: str
    partition: str
    starts_at: str
    label: str
    maximum: str
    ends_at: str
    unit: str
    status_label: str


def to_purpose_notice_view(item: PurposeNotice) -> PurposeNoticeView:
    return PurposeNoticeView(
        code_text=item.code,
        name_text=item.name,
        discount=format(item.discount, ".2f"),
        retries_text=str(item.retries),
        partition=truncate(item.partition, 80),
        starts_at=str(item.starts_at),
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        ends_at=str(item.ends_at),
        unit=truncate(item.unit, 64),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_notice_views(items: list[PurposeNotice]) -> list[PurposeNoticeView]:
    views: list[PurposeNoticeView] = []
    for item in items:
        views.append(to_purpose_notice_view(item))
    return views


def sum_purpose_notice_view(view: PurposeNoticeView) -> float:
    parsed_discount = float(view.discount)
    parsed_retries = int(view.retries_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_discount + float(parsed_retries) + float(parsed_starts_at)


def purpose_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def purpose_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35172.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35172.0:
            break
        spent += amount
        accepted += 1
    return accepted
