"""Access request summaries: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestSummaryStatus(StrEnum):
    """Where a access request summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AccessRequestSummary:
    """A access request summary as the access request team keeps it."""

    code: str
    title: str
    region: str
    starts_at: int
    threshold: float
    timezone: str
    status: AccessRequestSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestSummaryStatus) -> bool:
        match self.status:
            case AccessRequestSummaryStatus.OPEN:
                match next_:
                    case AccessRequestSummaryStatus.IN_REVIEW | AccessRequestSummaryStatus.ARCHIVED:
                        return True
                return False
            case AccessRequestSummaryStatus.IN_REVIEW:
                match next_:
                    case AccessRequestSummaryStatus.RESOLVED:
                        return True
                return False
            case AccessRequestSummaryStatus.RESOLVED:
                return next_ == AccessRequestSummaryStatus.ARCHIVED
            case AccessRequestSummaryStatus.REOPENED:
                match next_:
                    case AccessRequestSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(float(self.starts_at) - self.threshold, 2)

    def copy(self) -> AccessRequestSummary:
        return AccessRequestSummary(
            code=self.code,
            title=self.title,
            region=self.region,
            starts_at=self.starts_at,
            threshold=self.threshold,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_access_request_summary(code: str, title: str) -> AccessRequestSummary:
    """Starts a access request summary in status open."""
    return AccessRequestSummary(
        code=code,
        title=title,
        region="",
        starts_at=0,
        threshold=0.0,
        timezone="",
        status=AccessRequestSummaryStatus.OPEN,
    )


class AccessRequestSummaryRule(Protocol):
    """A rule a access request summary must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestSummary) -> list[str]: ...


@dataclass
class AccessRequestSummaryCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestSummaryTimezoneLengthRule:
    max_length: int

    def check(self, item: AccessRequestSummary) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestSummaryRequiredTitleRule:
    message: str

    def check(self, item: AccessRequestSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestSummaryCodeLengthRule:
    max_length: int

    def check(self, item: AccessRequestSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestSummaryRequiredTimezoneRule:
    message: str

    def check(self, item: AccessRequestSummary) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestSummaryValidator:
    """Runs every rule of a access request summary."""

    rules: list[AccessRequestSummaryRule]

    def validate(self, item: AccessRequestSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_summary_validator() -> AccessRequestSummaryValidator:
    return AccessRequestSummaryValidator(
        rules=[AccessRequestSummaryCodePrefixRule(prefix="ACM"), AccessRequestSummaryTimezoneLengthRule(max_length=64), AccessRequestSummaryRequiredTitleRule(message="access request summary needs this field"), AccessRequestSummaryCodeLengthRule(max_length=3600), AccessRequestSummaryRequiredTimezoneRule(message="access request summary needs an entry")],
    )


class AccessRequestSummaryModifier(Protocol):
    """One step of the access request summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestSummary, value: float) -> float: ...


@dataclass
class TieredAccessRequestSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionAccessRequestSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: AccessRequestSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAccessRequestSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAccessRequestSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AccessRequestSummaryEngine:
    """Runs the access request summary steps in order and keeps a trace of each."""

    steps: list[AccessRequestSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestSummary) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_summary_engine(flags: Registry) -> AccessRequestSummaryEngine:
    return AccessRequestSummaryEngine(
        steps=[TieredAccessRequestSummaryAdjuster(bounds=[3007.0, 4736.0, 9318.0], rates=[0.99, 1.07, 1.11]), RegionAccessRequestSummaryAdjuster(factors={"central": 1.29, "west": 1.24}), FlaggedAccessRequestSummaryAdjuster(flags=flags, flag="access-request-summary-batched", percent=8.4), RoundingAccessRequestSummaryAdjuster(step=0.1)],
        trace=[],
        floor=4.9,
        ceiling=72519.4,
    )


@dataclass
class AccessRequestSummaryReport:
    """Totals of access request summaries by region."""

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


def build_access_request_summary_report(
    title: str,
    items: list[AccessRequestSummary],
    clock: Clock,
) -> AccessRequestSummaryReport:
    groups: dict[str, list[AccessRequestSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AccessRequestSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return AccessRequestSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_access_request_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def access_request_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18800.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18800.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_access_request_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def access_request_summary_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
