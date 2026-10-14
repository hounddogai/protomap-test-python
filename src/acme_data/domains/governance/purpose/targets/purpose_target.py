"""Purpose targets: the record, its validation rules, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_group.manual_access_request_group import (
    ManualAccessRequestGroup,
    normalize_manual_access_request_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PurposeTargetStatus(StrEnum):
    """Where a purpose target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PurposeTarget:
    """A purpose target as the purpose team keeps it."""

    code: str
    title: str
    ends_at: int
    region: str
    locale: str
    capacity: int
    weight: float
    status: PurposeTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PurposeTargetStatus) -> bool:
        match self.status:
            case PurposeTargetStatus.PROPOSED:
                return next_ == PurposeTargetStatus.APPROVED or next_ == PurposeTargetStatus.REJECTED
            case PurposeTargetStatus.APPROVED:
                return next_ == PurposeTargetStatus.REJECTED
            case PurposeTargetStatus.REJECTED:
                match next_:
                    case PurposeTargetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PurposeTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'purpose target'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) - self.weight, 2)

    def copy(self) -> PurposeTarget:
        return PurposeTarget(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            region=self.region,
            locale=self.locale,
            capacity=self.capacity,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_purpose_target(code: str, title: str) -> PurposeTarget:
    """Starts a purpose target in status proposed."""
    return PurposeTarget(
        code=code,
        title=title,
        ends_at=0,
        region="",
        locale="",
        capacity=0,
        weight=0.0,
        status=PurposeTargetStatus.PROPOSED,
    )


class PurposeTargetRule(Protocol):
    """A rule a purpose target must pass. Check returns its problems, or none."""

    def check(self, item: PurposeTarget) -> list[str]: ...


@dataclass
class PurposeTargetRequiredTitleRule:
    message: str

    def check(self, item: PurposeTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeTargetCodePrefixRule:
    prefix: str

    def check(self, item: PurposeTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeTargetRequiredCodeRule:
    message: str

    def check(self, item: PurposeTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeTargetRegionLengthRule:
    max_length: int

    def check(self, item: PurposeTarget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeTargetCodeLengthRule:
    max_length: int

    def check(self, item: PurposeTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeTargetWeightRangeRule:
    min: float
    max: float

    def check(self, item: PurposeTarget) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeTargetValidator:
    """Runs every rule of a purpose target."""

    rules: list[PurposeTargetRule]

    def validate(self, item: PurposeTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_target_validator() -> PurposeTargetValidator:
    return PurposeTargetValidator(
        rules=[PurposeTargetRequiredTitleRule(message="purpose target needs an entry"), PurposeTargetCodePrefixRule(prefix="X"), PurposeTargetRequiredCodeRule(message="purpose target needs a value"), PurposeTargetRegionLengthRule(max_length=64), PurposeTargetCodeLengthRule(max_length=16), PurposeTargetWeightRangeRule(min=8.8, max=4665.4)],
    )


@dataclass
class PurposeTargetView:
    """How screens and exports show a purpose target."""

    code: str
    title_text: str
    ends_at: str
    region: str
    locale_text: str
    capacity: str
    weight: str
    status_label: str


def to_purpose_target_view(item: PurposeTarget) -> PurposeTargetView:
    return PurposeTargetView(
        code=truncate(item.code, 40),
        title_text=item.title,
        ends_at=str(item.ends_at),
        region=item.region,
        locale_text=item.locale,
        capacity=str(item.capacity),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_target_views(items: list[PurposeTarget]) -> list[PurposeTargetView]:
    views: list[PurposeTargetView] = []
    for item in items:
        views.append(to_purpose_target_view(item))
    return views


def sum_purpose_target_view(view: PurposeTargetView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_capacity = int(view.capacity)
    parsed_weight = float(view.weight)
    return float(parsed_ends_at) + float(parsed_capacity) + parsed_weight


@dataclass
class PurposeTargetReport:
    """Totals of purpose targets by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_purpose_target_report(title: str, items: list[PurposeTarget], clock: Clock) -> PurposeTargetReport:
    groups: dict[str, list[PurposeTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return PurposeTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_purpose_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_purpose_target_code(code: str) -> str:
    """Puts a purpose target code in its canonical PT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PT-"):
        return clean
    return f"PT-{clean.replace(' ', '-')}"


def purpose_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def purpose_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83398.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83398.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_manual_access_request_groups_for_target(items: list[ManualAccessRequestGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_purpose_targets_from_group(items: list[ManualAccessRequestGroup]) -> list[PurposeTarget]:
    out: list[PurposeTarget] = []
    for item in items:
        derived = new_purpose_target(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_purpose_target(item: PurposeTarget) -> str:
    return normalize_manual_access_request_group_code(item.code)
