"""Masking rule profiles: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleProfileStatus(StrEnum):
    """Where a masking rule profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MaskingRuleProfile:
    """A masking rule profile. Its code is unique within a tenant."""

    code: str
    title: str
    batch_size: int
    limit: int
    checksum: str
    grace_days: int
    channel: str
    source: str
    priority: int
    status: MaskingRuleProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleProfileStatus) -> bool:
        match self.status:
            case MaskingRuleProfileStatus.OPEN:
                return next_ == MaskingRuleProfileStatus.RESOLVED or next_ == MaskingRuleProfileStatus.REOPENED
            case MaskingRuleProfileStatus.IN_REVIEW:
                match next_:
                    case MaskingRuleProfileStatus.RESOLVED | MaskingRuleProfileStatus.ARCHIVED:
                        return True
                return False
            case MaskingRuleProfileStatus.RESOLVED:
                return next_ == MaskingRuleProfileStatus.REOPENED
            case MaskingRuleProfileStatus.REOPENED:
                match next_:
                    case MaskingRuleProfileStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_load(self) -> float:
        return round(float(self.limit) + float(self.priority), 2)

    def copy(self) -> MaskingRuleProfile:
        return MaskingRuleProfile(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            limit=self.limit,
            checksum=self.checksum,
            grace_days=self.grace_days,
            channel=self.channel,
            source=self.source,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_masking_rule_profile(code: str, title: str) -> MaskingRuleProfile:
    """Starts a masking rule profile in status open."""
    return MaskingRuleProfile(
        code=code,
        title=title,
        batch_size=0,
        limit=0,
        checksum="",
        grace_days=0,
        channel="",
        source="",
        priority=0,
        status=MaskingRuleProfileStatus.OPEN,
    )


class MaskingRuleProfileRule(Protocol):
    """A rule a masking rule profile must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleProfile) -> list[str]: ...


@dataclass
class MaskingRuleProfileRequiredChannelRule:
    message: str

    def check(self, item: MaskingRuleProfile) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleProfileLimitRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleProfile) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleProfileCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleProfileChannelLengthRule:
    max_length: int

    def check(self, item: MaskingRuleProfile) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleProfileBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleProfile) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleProfileValidator:
    """Runs every rule of a masking rule profile."""

    rules: list[MaskingRuleProfileRule]

    def validate(self, item: MaskingRuleProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_profile_validator() -> MaskingRuleProfileValidator:
    return MaskingRuleProfileValidator(
        rules=[MaskingRuleProfileRequiredChannelRule(message="masking rule profile needs this field"), MaskingRuleProfileLimitRangeRule(min=1000, max=1000), MaskingRuleProfileCodePrefixRule(prefix="X"), MaskingRuleProfileChannelLengthRule(max_length=32), MaskingRuleProfileBatchSizeRangeRule(min=1000, max=1000)],
    )


class MaskingRuleProfileFactor(Protocol):
    """One step of the masking rule profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleProfile, value: float) -> float: ...


@dataclass
class MinimumMaskingRuleProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMaskingRuleProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentMaskingRuleProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelMaskingRuleProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: MaskingRuleProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingMaskingRuleProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMaskingRuleProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MaskingRuleProfileEngine:
    """Runs the masking rule profile steps in order and keeps a trace of each."""

    steps: list[MaskingRuleProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MaskingRuleProfile) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_masking_rule_profile_engine(flags: Registry) -> MaskingRuleProfileEngine:
    return MaskingRuleProfileEngine(
        steps=[MinimumMaskingRuleProfileAdjuster(minimum=48.5), FlaggedMaskingRuleProfileAdjuster(flags=flags, flag="masking-rule-profile-batched", percent=-7.3), PercentMaskingRuleProfileAdjuster(percent=-5.2), ChannelMaskingRuleProfileAdjuster(factors={"retail": 1.05}), RoundingMaskingRuleProfileAdjuster(step=5.0), CapMaskingRuleProfileAdjuster(cap=16637.0)],
        trace=[],
        floor=2.9,
        ceiling=61536.2,
    )


@dataclass
class MaskingRuleProfileView:
    """How screens and exports show a masking rule profile."""

    code: str
    title_text: str
    batch_size: str
    limit: str
    checksum_text: str
    grace_days: str
    channel: str
    source: str
    priority: str
    status_label: str


def to_masking_rule_profile_view(item: MaskingRuleProfile) -> MaskingRuleProfileView:
    return MaskingRuleProfileView(
        code=item.code,
        title_text=truncate(item.title, 80),
        batch_size=str(item.batch_size),
        limit=str(item.limit),
        checksum_text=truncate(item.checksum, 80),
        grace_days=str(item.grace_days),
        channel=item.channel,
        source=truncate(item.source, 40),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_profile_views(items: list[MaskingRuleProfile]) -> list[MaskingRuleProfileView]:
    views: list[MaskingRuleProfileView] = []
    for item in items:
        views.append(to_masking_rule_profile_view(item))
    return views


def sum_masking_rule_profile_view(view: MaskingRuleProfileView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_limit = int(view.limit)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_batch_size) + float(parsed_limit) + float(parsed_grace_days)


@dataclass
class MaskingRuleProfileReport:
    """Totals of masking rule profiles by channel."""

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


def build_masking_rule_profile_report(
    title: str,
    items: list[MaskingRuleProfile],
    clock: Clock,
) -> MaskingRuleProfileReport:
    groups: dict[str, list[MaskingRuleProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MaskingRuleProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return MaskingRuleProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_masking_rule_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_masking_rule_profile_code(code: str) -> str:
    """Puts a masking rule profile code in its canonical MRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRP-"):
        return clean
    return f"MRP-{clean.replace(' ', '-')}"


def masking_rule_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
