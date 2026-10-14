"""Masking rule requests: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.milestone.access_request_audit import access_request_audit_weight
from acme_data.domains.governance.access_request.milestone.access_request_milestone import AccessRequestMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleRequestStatus(StrEnum):
    """Where a masking rule request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MaskingRuleRequest:
    """The record of a masking rule request and its current status."""

    code: str
    title: str
    region: str
    threshold: float
    null_ratio: float
    active: bool
    version: int
    retries: int
    dataset_id: str
    checksum: str
    status: MaskingRuleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleRequestStatus) -> bool:
        match self.status:
            case MaskingRuleRequestStatus.NEW:
                return next_ == MaskingRuleRequestStatus.QUEUED
            case MaskingRuleRequestStatus.QUEUED:
                return next_ == MaskingRuleRequestStatus.RUNNING or next_ == MaskingRuleRequestStatus.DONE
            case MaskingRuleRequestStatus.RUNNING:
                return next_ == MaskingRuleRequestStatus.FAILED
            case MaskingRuleRequestStatus.DONE:
                return next_ == MaskingRuleRequestStatus.FAILED
        return False

    def move_to(self, next_: MaskingRuleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'masking rule request'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.version) * self.threshold, 2)

    def copy(self) -> MaskingRuleRequest:
        return MaskingRuleRequest(
            code=self.code,
            title=self.title,
            region=self.region,
            threshold=self.threshold,
            null_ratio=self.null_ratio,
            active=self.active,
            version=self.version,
            retries=self.retries,
            dataset_id=self.dataset_id,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_masking_rule_request(code: str, title: str) -> MaskingRuleRequest:
    """Starts a masking rule request in status new."""
    return MaskingRuleRequest(
        code=code,
        title=title,
        region="",
        threshold=0.0,
        null_ratio=0.0,
        active=False,
        version=0,
        retries=0,
        dataset_id="",
        checksum="",
        status=MaskingRuleRequestStatus.NEW,
    )


class MaskingRuleRequestRule(Protocol):
    """A rule a masking rule request must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleRequest) -> list[str]: ...


@dataclass
class MaskingRuleRequestRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleRequest) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleRequestActiveGuardRule:
    limit: float

    def check(self, item: MaskingRuleRequest) -> list[str]:
        if item.active and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while active"]
        return []


@dataclass
class MaskingRuleRequestValidator:
    """Runs every rule of a masking rule request."""

    rules: list[MaskingRuleRequestRule]

    def validate(self, item: MaskingRuleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_request_validator() -> MaskingRuleRequestValidator:
    return MaskingRuleRequestValidator(
        rules=[MaskingRuleRequestRequiredCodeRule(message="masking rule request needs an entry"), MaskingRuleRequestThresholdRangeRule(min=5.6, max=680.4), MaskingRuleRequestActiveGuardRule(limit=3.7)],
    )


@dataclass
class MaskingRuleRequestView:
    """How screens and exports show a masking rule request."""

    code: str
    title_text: str
    region_text: str
    threshold: str
    null_ratio: str
    active: str
    version_text: str
    retries_text: str
    dataset_id: str
    checksum_text: str
    status_label: str


def to_masking_rule_request_view(item: MaskingRuleRequest) -> MaskingRuleRequestView:
    return MaskingRuleRequestView(
        code=truncate(item.code, 80),
        title_text=item.title,
        region_text=truncate(item.region, 40),
        threshold=format(item.threshold, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        active=f"{item.active}",
        version_text=str(item.version),
        retries_text=str(item.retries),
        dataset_id=truncate(item.dataset_id, 120),
        checksum_text=truncate(item.checksum, 120),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_request_views(items: list[MaskingRuleRequest]) -> list[MaskingRuleRequestView]:
    views: list[MaskingRuleRequestView] = []
    for item in items:
        views.append(to_masking_rule_request_view(item))
    return views


def sum_masking_rule_request_view(view: MaskingRuleRequestView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_null_ratio = float(view.null_ratio)
    parsed_version = int(view.version_text)
    return parsed_threshold + parsed_null_ratio + float(parsed_version)


@dataclass
class MaskingRuleRequestReport:
    """Totals of masking rule requests by region."""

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


def build_masking_rule_request_report(
    title: str,
    items: list[MaskingRuleRequest],
    clock: Clock,
) -> MaskingRuleRequestReport:
    groups: dict[str, list[MaskingRuleRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MaskingRuleRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return MaskingRuleRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def masking_rule_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_masking_rule_request_code(code: str) -> str:
    """Puts a masking rule request code in its canonical MRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRR-"):
        return clean
    return f"MRR-{clean.replace(' ', '-')}"


def classify_masking_rule_request(score: float) -> str:
    """Names the band a masking rule request score falls in."""
    if score < 8.4:
        return "watch"
    if score < 13.6:
        return "critical"
    if score < 58.4:
        return "minimal"
    if score < 96.6:
        return "elevated"
    return "high"


def summarize_access_request_milestones_for_request(items: list[AccessRequestMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_masking_rule_requests_from_milestone(items: list[AccessRequestMilestone]) -> list[MaskingRuleRequest]:
    out: list[MaskingRuleRequest] = []
    for item in items:
        derived = new_masking_rule_request(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_masking_rule_request(item: MaskingRuleRequest) -> float:
    return access_request_audit_weight(7, True)
