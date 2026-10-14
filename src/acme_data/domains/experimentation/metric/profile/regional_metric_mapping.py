"""Regional metric mappings: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalMetricMappingStatus(StrEnum):
    """Where a regional metric mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalMetricMapping:
    """One regional metric mapping, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    bytes_scanned: int
    job_id: str
    pinned: bool
    label: str
    tags: list[str]
    region: str
    currency: str
    batch_size: int
    status: RegionalMetricMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMetricMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalMetricMappingStatus) -> bool:
        match self.status:
            case RegionalMetricMappingStatus.IDLE:
                return next_ == RegionalMetricMappingStatus.WARMING or next_ == RegionalMetricMappingStatus.DRAINING
            case RegionalMetricMappingStatus.WARMING:
                return next_ == RegionalMetricMappingStatus.READY
            case RegionalMetricMappingStatus.READY:
                return next_ == RegionalMetricMappingStatus.DRAINING or next_ == RegionalMetricMappingStatus.STOPPED
            case RegionalMetricMappingStatus.DRAINING:
                return next_ == RegionalMetricMappingStatus.STOPPED
        return False

    def move_to(self, next_: RegionalMetricMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional metric mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.bytes_scanned) + float(self.batch_size), 2)

    def copy(self) -> RegionalMetricMapping:
        return RegionalMetricMapping(
            code=self.code,
            name=self.name,
            summary=self.summary,
            bytes_scanned=self.bytes_scanned,
            job_id=self.job_id,
            pinned=self.pinned,
            label=self.label,
            tags=self.tags,
            region=self.region,
            currency=self.currency,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_metric_mapping(code: str, name: str) -> RegionalMetricMapping:
    """Starts a regional metric mapping in status idle."""
    return RegionalMetricMapping(
        code=code,
        name=name,
        summary="",
        bytes_scanned=0,
        job_id="",
        pinned=False,
        label="",
        tags=[],
        region="",
        currency="",
        batch_size=0,
        status=RegionalMetricMappingStatus.IDLE,
    )


class RegionalMetricMappingRule(Protocol):
    """A rule a regional metric mapping must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMetricMapping) -> list[str]: ...


@dataclass
class RegionalMetricMappingCodePrefixRule:
    prefix: str

    def check(self, item: RegionalMetricMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalMetricMappingSummaryLengthRule:
    max_length: int

    def check(self, item: RegionalMetricMapping) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMetricMappingTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RegionalMetricMapping) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RegionalMetricMappingRequiredJobIdRule:
    message: str

    def check(self, item: RegionalMetricMapping) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricMappingRequiredCodeRule:
    message: str

    def check(self, item: RegionalMetricMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricMappingRequiredNameRule:
    message: str

    def check(self, item: RegionalMetricMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMetricMappingValidator:
    """Runs every rule of a regional metric mapping."""

    rules: list[RegionalMetricMappingRule]

    def validate(self, item: RegionalMetricMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMetricMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMetricMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_metric_mapping_validator() -> RegionalMetricMappingValidator:
    return RegionalMetricMappingValidator(
        rules=[RegionalMetricMappingCodePrefixRule(prefix="ACM"), RegionalMetricMappingSummaryLengthRule(max_length=80), RegionalMetricMappingTagsLimitRule(max_count=1000, banned=["seasonal"]), RegionalMetricMappingRequiredJobIdRule(message="regional metric mapping needs this field"), RegionalMetricMappingRequiredCodeRule(message="regional metric mapping needs an entry"), RegionalMetricMappingRequiredNameRule(message="regional metric mapping needs an entry")],
    )


@dataclass
class RegionalMetricMappingView:
    """How screens and exports show a regional metric mapping."""

    code: str
    name: str
    summary_text: str
    bytes_scanned: str
    job_id: str
    pinned: str
    label_text: str
    region: str
    currency_text: str
    batch_size: str
    status_label: str


def to_regional_metric_mapping_view(item: RegionalMetricMapping) -> RegionalMetricMappingView:
    return RegionalMetricMappingView(
        code=truncate(item.code, 64),
        name=item.name,
        summary_text=truncate(item.summary, 64),
        bytes_scanned=str(item.bytes_scanned),
        job_id=item.job_id,
        pinned=f"{item.pinned}",
        label_text=item.label,
        region=truncate(item.region, 64),
        currency_text=item.currency,
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_regional_metric_mapping_views(items: list[RegionalMetricMapping]) -> list[RegionalMetricMappingView]:
    views: list[RegionalMetricMappingView] = []
    for item in items:
        views.append(to_regional_metric_mapping_view(item))
    return views


def sum_regional_metric_mapping_view(view: RegionalMetricMappingView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_bytes_scanned) + float(parsed_batch_size)


def probe_regional_metric_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-metric-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_metric_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
