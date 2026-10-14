"""Retention quotas: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.manifests.access_request_review import (
    AccessRequestReview,
    access_request_review_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionQuotaStatus(StrEnum):
    """Where a retention quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RetentionQuota:
    """A retention quota as the retention team keeps it."""

    code: str
    label: str
    retries: int
    row_count: int
    drift: float
    threshold: float
    segment: str
    phone: str
    notes: str
    discount: float
    status: RetentionQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RetentionQuotaStatus) -> bool:
        match self.status:
            case RetentionQuotaStatus.IDLE:
                match next_:
                    case RetentionQuotaStatus.READY:
                        return True
                return False
            case RetentionQuotaStatus.WARMING:
                return next_ == RetentionQuotaStatus.DRAINING or next_ == RetentionQuotaStatus.STOPPED
            case RetentionQuotaStatus.READY:
                match next_:
                    case RetentionQuotaStatus.STOPPED:
                        return True
                return False
            case RetentionQuotaStatus.DRAINING:
                match next_:
                    case RetentionQuotaStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(float(self.row_count) - float(self.retries), 2)

    def copy(self) -> RetentionQuota:
        return RetentionQuota(
            code=self.code,
            label=self.label,
            retries=self.retries,
            row_count=self.row_count,
            drift=self.drift,
            threshold=self.threshold,
            segment=self.segment,
            phone=self.phone,
            notes=self.notes,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_retention_quota(code: str, label: str) -> RetentionQuota:
    """Starts a retention quota in status idle."""
    return RetentionQuota(
        code=code,
        label=label,
        retries=0,
        row_count=0,
        drift=0.0,
        threshold=0.0,
        segment="",
        phone="",
        notes="",
        discount=0.0,
        status=RetentionQuotaStatus.IDLE,
    )


class RetentionQuotaRule(Protocol):
    """A rule a retention quota must pass. Check returns its problems, or none."""

    def check(self, item: RetentionQuota) -> list[str]: ...


@dataclass
class RetentionQuotaRequiredCodeRule:
    message: str

    def check(self, item: RetentionQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionQuotaLabelLengthRule:
    max_length: int

    def check(self, item: RetentionQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionQuotaPhoneLengthRule:
    max_length: int

    def check(self, item: RetentionQuota) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RetentionQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class RetentionQuotaCodePrefixRule:
    prefix: str

    def check(self, item: RetentionQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RetentionQuotaValidator:
    """Runs every rule of a retention quota."""

    rules: list[RetentionQuotaRule]

    def validate(self, item: RetentionQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_quota_validator() -> RetentionQuotaValidator:
    return RetentionQuotaValidator(
        rules=[RetentionQuotaRequiredCodeRule(message="retention quota needs this field"), RetentionQuotaLabelLengthRule(max_length=1000), RetentionQuotaPhoneLengthRule(max_length=86400), RetentionQuotaAllowedLabelRule(allowed=["adaptive", "pending"]), RetentionQuotaCodePrefixRule(prefix="ACM")],
    )


class RetentionQuotaAdjuster(Protocol):
    """One step of the retention quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionQuota, value: float) -> float: ...


@dataclass
class RetentionQuotaRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: RetentionQuota, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class SegmentRetentionQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RetentionQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentRetentionQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRetentionQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRetentionQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RetentionQuotaEngine:
    """Runs the retention quota steps in order and keeps a trace of each."""

    steps: list[RetentionQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RetentionQuota) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_retention_quota_engine() -> RetentionQuotaEngine:
    return RetentionQuotaEngine(
        steps=[RetentionQuotaRetriesOffsetAdjuster(weight=0.62), SegmentRetentionQuotaAdjuster(factors={"central": 1.07, "retail": 1.21, "north": 0.88}), PercentRetentionQuotaAdjuster(percent=24.1), CapRetentionQuotaAdjuster(cap=46608.0), MinimumRetentionQuotaAdjuster(minimum=32.4)],
        trace=[],
        floor=3.6,
        ceiling=88042.5,
    )


@dataclass
class RetentionQuotaView:
    """How screens and exports show a retention quota."""

    code_text: str
    label: str
    retries: str
    row_count: str
    drift: str
    threshold: str
    segment: str
    phone: str
    notes_text: str
    discount: str
    status_label: str


def to_retention_quota_view(item: RetentionQuota) -> RetentionQuotaView:
    return RetentionQuotaView(
        code_text=item.code,
        label=item.label,
        retries=str(item.retries),
        row_count=str(item.row_count),
        drift=format(item.drift, ".2f"),
        threshold=format(item.threshold, ".2f"),
        segment=item.segment,
        phone=item.phone,
        notes_text=item.notes,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_retention_quota_views(items: list[RetentionQuota]) -> list[RetentionQuotaView]:
    views: list[RetentionQuotaView] = []
    for item in items:
        views.append(to_retention_quota_view(item))
    return views


def sum_retention_quota_view(view: RetentionQuotaView) -> float:
    parsed_retries = int(view.retries)
    parsed_row_count = int(view.row_count)
    parsed_drift = float(view.drift)
    return float(parsed_retries) + float(parsed_row_count) + parsed_drift


@dataclass
class RetentionQuotaReport:
    """Totals of retention quotas by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_retention_quota_report(title: str, items: list[RetentionQuota], clock: Clock) -> RetentionQuotaReport:
    groups: dict[str, list[RetentionQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return RetentionQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def retention_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_retention_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_retention_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_retention_quota(score: float) -> str:
    """Names the band a retention quota score falls in."""
    if score < 25.6:
        return "watch"
    if score < 88.6:
        return "minimal"
    return "high"


def summarize_access_request_reviews_for_quota(items: list[AccessRequestReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_retention_quotas_from_review(items: list[AccessRequestReview]) -> list[RetentionQuota]:
    out: list[RetentionQuota] = []
    for item in items:
        derived = new_retention_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_retention_quota(item: RetentionQuota) -> str:
    return access_request_review_bucket(item.effective_volume())
