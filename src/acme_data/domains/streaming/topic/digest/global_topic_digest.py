"""Global topic digests: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class GlobalTopicDigestStatus(StrEnum):
    """Where a global topic digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalTopicDigest:
    """A global topic digest as the topic team keeps it."""

    code: str
    title: str
    label: str
    timezone: str
    source: str
    visible: bool
    sample_rate: float
    status: GlobalTopicDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTopicDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalTopicDigestStatus) -> bool:
        match self.status:
            case GlobalTopicDigestStatus.NEW:
                match next_:
                    case GlobalTopicDigestStatus.QUEUED | GlobalTopicDigestStatus.FAILED:
                        return True
                return False
            case GlobalTopicDigestStatus.QUEUED:
                match next_:
                    case GlobalTopicDigestStatus.DONE | GlobalTopicDigestStatus.FAILED:
                        return True
                return False
            case GlobalTopicDigestStatus.RUNNING:
                match next_:
                    case GlobalTopicDigestStatus.DONE | GlobalTopicDigestStatus.FAILED:
                        return True
                return False
            case GlobalTopicDigestStatus.DONE:
                match next_:
                    case GlobalTopicDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTopicDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global topic digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global topic digest'} {self.code}"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> GlobalTopicDigest:
        return GlobalTopicDigest(
            code=self.code,
            title=self.title,
            label=self.label,
            timezone=self.timezone,
            source=self.source,
            visible=self.visible,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_topic_digest(code: str, title: str) -> GlobalTopicDigest:
    """Starts a global topic digest in status new."""
    return GlobalTopicDigest(
        code=code,
        title=title,
        label="",
        timezone="",
        source="",
        visible=False,
        sample_rate=0.0,
        status=GlobalTopicDigestStatus.NEW,
    )


class GlobalTopicDigestRule(Protocol):
    """A rule a global topic digest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTopicDigest) -> list[str]: ...


@dataclass
class GlobalTopicDigestRequiredLabelRule:
    message: str

    def check(self, item: GlobalTopicDigest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTopicDigestRequiredCodeRule:
    message: str

    def check(self, item: GlobalTopicDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTopicDigestTimezoneLengthRule:
    max_length: int

    def check(self, item: GlobalTopicDigest) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTopicDigestRequiredTimezoneRule:
    message: str

    def check(self, item: GlobalTopicDigest) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTopicDigestValidator:
    """Runs every rule of a global topic digest."""

    rules: list[GlobalTopicDigestRule]

    def validate(self, item: GlobalTopicDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalTopicDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTopicDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_topic_digest_validator() -> GlobalTopicDigestValidator:
    return GlobalTopicDigestValidator(
        rules=[GlobalTopicDigestRequiredLabelRule(message="global topic digest needs a value"), GlobalTopicDigestRequiredCodeRule(message="global topic digest needs an entry"), GlobalTopicDigestTimezoneLengthRule(max_length=16), GlobalTopicDigestRequiredTimezoneRule(message="global topic digest needs a value")],
    )


@dataclass
class GlobalTopicDigestView:
    """How screens and exports show a global topic digest."""

    code: str
    title: str
    label: str
    timezone_text: str
    source: str
    visible_text: str
    sample_rate_text: str
    status_label: str


def to_global_topic_digest_view(item: GlobalTopicDigest) -> GlobalTopicDigestView:
    return GlobalTopicDigestView(
        code=item.code,
        title=item.title,
        label=item.label,
        timezone_text=item.timezone,
        source=item.source,
        visible_text=f"{item.visible}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_topic_digest_views(items: list[GlobalTopicDigest]) -> list[GlobalTopicDigestView]:
    views: list[GlobalTopicDigestView] = []
    for item in items:
        views.append(to_global_topic_digest_view(item))
    return views


def sum_global_topic_digest_view(view: GlobalTopicDigestView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_sample_rate


def global_topic_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_global_topic_digest(score: float) -> str:
    """Names the band a global topic digest score falls in."""
    if score < 4.3:
        return "ok"
    if score < 15.0:
        return "low"
    if score < 35.0:
        return "medium"
    if score < 94.2:
        return "high"
    return "elevated"


def merge_global_topic_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
