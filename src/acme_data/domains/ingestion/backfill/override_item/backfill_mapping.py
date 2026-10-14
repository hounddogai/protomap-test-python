"""Backfill mappings: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BackfillMappingStatus(StrEnum):
    """Where a backfill mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BackfillMapping:
    """A backfill mapping. Its code is unique within a tenant."""

    code: str
    title: str
    ratio: float
    job_id: str
    starts_at: int
    owner_id: str
    status: BackfillMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillMappingStatus) -> bool:
        match self.status:
            case BackfillMappingStatus.REQUESTED:
                match next_:
                    case BackfillMappingStatus.REVOKED:
                        return True
                return False
            case BackfillMappingStatus.GRANTED:
                return next_ == BackfillMappingStatus.EXPIRED
            case BackfillMappingStatus.REVOKED:
                match next_:
                    case BackfillMappingStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_total(self) -> float:
        return round(self.ratio * float(self.starts_at), 2)

    def copy(self) -> BackfillMapping:
        return BackfillMapping(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            job_id=self.job_id,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_backfill_mapping(code: str, title: str) -> BackfillMapping:
    """Starts a backfill mapping in status requested."""
    return BackfillMapping(
        code=code,
        title=title,
        ratio=0.0,
        job_id="",
        starts_at=0,
        owner_id="",
        status=BackfillMappingStatus.REQUESTED,
    )


class BackfillMappingRule(Protocol):
    """A rule a backfill mapping must pass. Check returns its problems, or none."""

    def check(self, item: BackfillMapping) -> list[str]: ...


@dataclass
class BackfillMappingCodeLengthRule:
    max_length: int

    def check(self, item: BackfillMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillMappingTitleLengthRule:
    max_length: int

    def check(self, item: BackfillMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillMappingRatioRangeRule:
    min: float
    max: float

    def check(self, item: BackfillMapping) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class BackfillMappingCodePrefixRule:
    prefix: str

    def check(self, item: BackfillMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BackfillMappingRequiredTitleRule:
    message: str

    def check(self, item: BackfillMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillMappingJobIdLengthRule:
    max_length: int

    def check(self, item: BackfillMapping) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillMappingValidator:
    """Runs every rule of a backfill mapping."""

    rules: list[BackfillMappingRule]

    def validate(self, item: BackfillMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_mapping_validator() -> BackfillMappingValidator:
    return BackfillMappingValidator(
        rules=[BackfillMappingCodeLengthRule(max_length=16), BackfillMappingTitleLengthRule(max_length=32), BackfillMappingRatioRangeRule(min=0.7, max=2167.0), BackfillMappingCodePrefixRule(prefix="OPS"), BackfillMappingRequiredTitleRule(message="backfill mapping needs this field"), BackfillMappingJobIdLengthRule(max_length=16)],
    )


@dataclass
class BackfillMappingView:
    """How screens and exports show a backfill mapping."""

    code: str
    title_text: str
    ratio_text: str
    job_id: str
    starts_at: str
    owner_id: str
    status_label: str


def to_backfill_mapping_view(item: BackfillMapping) -> BackfillMappingView:
    return BackfillMappingView(
        code=item.code,
        title_text=item.title,
        ratio_text=format(item.ratio, ".2f"),
        job_id=item.job_id,
        starts_at=str(item.starts_at),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_backfill_mapping_views(items: list[BackfillMapping]) -> list[BackfillMappingView]:
    views: list[BackfillMappingView] = []
    for item in items:
        views.append(to_backfill_mapping_view(item))
    return views


def sum_backfill_mapping_view(view: BackfillMappingView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_ratio + float(parsed_starts_at)


def backfill_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_backfill_mapping_code(code: str) -> str:
    """Puts a backfill mapping code in its canonical BM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BM-"):
        return clean
    return f"BM-{clean.replace(' ', '-')}"
