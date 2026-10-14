"""Legacy consent thresholds: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyConsentThresholdStatus(StrEnum):
    """Where a legacy consent threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyConsentThreshold:
    """One legacy consent threshold, with what the planners need to act on it."""

    code: str
    name: str
    watermark: int
    approved: bool
    tags: list[str]
    label: str
    rate: float
    job_id: str
    contact_email: str
    status: LegacyConsentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsentThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyConsentThresholdStatus) -> bool:
        match self.status:
            case LegacyConsentThresholdStatus.NEW:
                return next_ == LegacyConsentThresholdStatus.QUEUED or next_ == LegacyConsentThresholdStatus.FAILED
            case LegacyConsentThresholdStatus.QUEUED:
                return next_ == LegacyConsentThresholdStatus.RUNNING
            case LegacyConsentThresholdStatus.RUNNING:
                return next_ == LegacyConsentThresholdStatus.FAILED
            case LegacyConsentThresholdStatus.DONE:
                match next_:
                    case LegacyConsentThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConsentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consent threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy consent threshold'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.watermark) - self.rate, 2)

    def copy(self) -> LegacyConsentThreshold:
        return LegacyConsentThreshold(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            approved=self.approved,
            tags=self.tags,
            label=self.label,
            rate=self.rate,
            job_id=self.job_id,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_consent_threshold(code: str, name: str) -> LegacyConsentThreshold:
    """Starts a legacy consent threshold in status new."""
    return LegacyConsentThreshold(
        code=code,
        name=name,
        watermark=0,
        approved=False,
        tags=[],
        label="",
        rate=0.0,
        job_id="",
        contact_email="",
        status=LegacyConsentThresholdStatus.NEW,
    )


class LegacyConsentThresholdRule(Protocol):
    """A rule a legacy consent threshold must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConsentThreshold) -> list[str]: ...


@dataclass
class LegacyConsentThresholdLabelLengthRule:
    max_length: int

    def check(self, item: LegacyConsentThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConsentThresholdCodeLengthRule:
    max_length: int

    def check(self, item: LegacyConsentThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyConsentThresholdTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LegacyConsentThreshold) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LegacyConsentThresholdCodePrefixRule:
    prefix: str

    def check(self, item: LegacyConsentThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyConsentThresholdValidator:
    """Runs every rule of a legacy consent threshold."""

    rules: list[LegacyConsentThresholdRule]

    def validate(self, item: LegacyConsentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyConsentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConsentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_consent_threshold_validator() -> LegacyConsentThresholdValidator:
    return LegacyConsentThresholdValidator(
        rules=[LegacyConsentThresholdLabelLengthRule(max_length=80), LegacyConsentThresholdCodeLengthRule(max_length=64), LegacyConsentThresholdTagsLimitRule(max_count=64, banned=[]), LegacyConsentThresholdCodePrefixRule(prefix="ACM")],
    )


def classify_legacy_consent_threshold(score: float) -> str:
    """Names the band a legacy consent threshold score falls in."""
    if score < 2.0:
        return "medium"
    if score < 55.3:
        return "ok"
    return "high"


def legacy_consent_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_legacy_consent_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-consent-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
