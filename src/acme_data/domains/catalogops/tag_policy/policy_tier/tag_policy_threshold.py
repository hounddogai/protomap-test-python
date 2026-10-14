"""Tag policy thresholds: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyThresholdStatus(StrEnum):
    """Where a tag policy threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TagPolicyThreshold:
    """One tag policy threshold, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    expires_at: int
    currency: str
    ratio: float
    bytes_scanned: int
    schema_version: int
    maximum: float
    status: TagPolicyThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TagPolicyThresholdStatus) -> bool:
        match self.status:
            case TagPolicyThresholdStatus.PROPOSED:
                return next_ == TagPolicyThresholdStatus.APPROVED
            case TagPolicyThresholdStatus.APPROVED:
                return next_ == TagPolicyThresholdStatus.WITHDRAWN
            case TagPolicyThresholdStatus.REJECTED:
                match next_:
                    case TagPolicyThresholdStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_load(self) -> float:
        return round(float(self.bytes_scanned) + float(self.expires_at), 2)

    def copy(self) -> TagPolicyThreshold:
        return TagPolicyThreshold(
            code=self.code,
            title=self.title,
            channel=self.channel,
            expires_at=self.expires_at,
            currency=self.currency,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            schema_version=self.schema_version,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tag_policy_threshold(code: str, title: str) -> TagPolicyThreshold:
    """Starts a tag policy threshold in status proposed."""
    return TagPolicyThreshold(
        code=code,
        title=title,
        channel="",
        expires_at=0,
        currency="",
        ratio=0.0,
        bytes_scanned=0,
        schema_version=0,
        maximum=0.0,
        status=TagPolicyThresholdStatus.PROPOSED,
    )


class TagPolicyThresholdRule(Protocol):
    """A rule a tag policy threshold must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyThreshold) -> list[str]: ...


@dataclass
class TagPolicyThresholdRatioRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyThreshold) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyThresholdRequiredChannelRule:
    message: str

    def check(self, item: TagPolicyThreshold) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyThresholdExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyThreshold) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyThresholdCurrencyLengthRule:
    max_length: int

    def check(self, item: TagPolicyThreshold) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyThresholdSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyThreshold) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyThresholdCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyThresholdValidator:
    """Runs every rule of a tag policy threshold."""

    rules: list[TagPolicyThresholdRule]

    def validate(self, item: TagPolicyThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_threshold_validator() -> TagPolicyThresholdValidator:
    return TagPolicyThresholdValidator(
        rules=[TagPolicyThresholdRatioRangeRule(min=3.8, max=2261.5), TagPolicyThresholdRequiredChannelRule(message="tag policy threshold needs a value"), TagPolicyThresholdExpiresAtRangeRule(min=3600, max=3600), TagPolicyThresholdCurrencyLengthRule(max_length=255), TagPolicyThresholdSchemaVersionRangeRule(min=16, max=80), TagPolicyThresholdCodeLengthRule(max_length=120)],
    )


@dataclass
class TagPolicyThresholdView:
    """How screens and exports show a tag policy threshold."""

    code: str
    title_text: str
    channel_text: str
    expires_at: str
    currency: str
    ratio_text: str
    bytes_scanned: str
    schema_version: str
    maximum: str
    status_label: str


def to_tag_policy_threshold_view(item: TagPolicyThreshold) -> TagPolicyThresholdView:
    return TagPolicyThresholdView(
        code=item.code,
        title_text=truncate(item.title, 80),
        channel_text=item.channel,
        expires_at=str(item.expires_at),
        currency=item.currency,
        ratio_text=format(item.ratio, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        schema_version=str(item.schema_version),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_threshold_views(items: list[TagPolicyThreshold]) -> list[TagPolicyThresholdView]:
    views: list[TagPolicyThresholdView] = []
    for item in items:
        views.append(to_tag_policy_threshold_view(item))
    return views


def sum_tag_policy_threshold_view(view: TagPolicyThresholdView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_ratio = float(view.ratio_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_expires_at) + parsed_ratio + float(parsed_bytes_scanned)


@dataclass
class TagPolicyThresholdReport:
    """Totals of tag policy thresholds by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_tag_policy_threshold_report(
    title: str,
    items: list[TagPolicyThreshold],
    clock: Clock,
) -> TagPolicyThresholdReport:
    groups: dict[str, list[TagPolicyThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicyThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return TagPolicyThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tag_policy_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17944.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17944.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_tag_policy_threshold_code(code: str) -> str:
    """Puts a tag policy threshold code in its canonical TPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPT-"):
        return clean
    return f"TPT-{clean.replace(' ', '-')}"
