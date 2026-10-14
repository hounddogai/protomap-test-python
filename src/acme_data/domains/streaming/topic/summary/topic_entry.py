"""Topic entries: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TopicEntryStatus(StrEnum):
    """Where a topic entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TopicEntry:
    """One topic entry, with what the planners need to act on it."""

    code: str
    label: str
    accuracy: float
    maximum: float
    archived: bool
    drift: float
    external_ref: str
    status: TopicEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TopicEntryStatus) -> bool:
        match self.status:
            case TopicEntryStatus.IDLE:
                return next_ == TopicEntryStatus.READY or next_ == TopicEntryStatus.DRAINING
            case TopicEntryStatus.WARMING:
                return next_ == TopicEntryStatus.READY
            case TopicEntryStatus.READY:
                match next_:
                    case TopicEntryStatus.STOPPED:
                        return True
                return False
            case TopicEntryStatus.DRAINING:
                match next_:
                    case TopicEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'topic entry'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.drift + self.maximum, 2)

    def copy(self) -> TopicEntry:
        return TopicEntry(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            maximum=self.maximum,
            archived=self.archived,
            drift=self.drift,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_topic_entry(code: str, label: str) -> TopicEntry:
    """Starts a topic entry in status idle."""
    return TopicEntry(
        code=code,
        label=label,
        accuracy=0.0,
        maximum=0.0,
        archived=False,
        drift=0.0,
        external_ref="",
        status=TopicEntryStatus.IDLE,
    )


class TopicEntryRule(Protocol):
    """A rule a topic entry must pass. Check returns its problems, or none."""

    def check(self, item: TopicEntry) -> list[str]: ...


@dataclass
class TopicEntryRequiredCodeRule:
    message: str

    def check(self, item: TopicEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicEntryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TopicEntry) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicEntryAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: TopicEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is out of range"]
        return []


@dataclass
class TopicEntryExternalRefLengthRule:
    max_length: int

    def check(self, item: TopicEntry) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicEntryCodePrefixRule:
    prefix: str

    def check(self, item: TopicEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TopicEntryDriftRangeRule:
    min: float
    max: float

    def check(self, item: TopicEntry) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class TopicEntryValidator:
    """Runs every rule of a topic entry."""

    rules: list[TopicEntryRule]

    def validate(self, item: TopicEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_entry_validator() -> TopicEntryValidator:
    return TopicEntryValidator(
        rules=[TopicEntryRequiredCodeRule(message="topic entry needs this field"), TopicEntryMaximumRangeRule(min=4.1, max=1779.7), TopicEntryAllowedExternalRefRule(allowed=["capped", "regional"]), TopicEntryExternalRefLengthRule(max_length=1000), TopicEntryCodePrefixRule(prefix="ACM"), TopicEntryDriftRangeRule(min=7.8, max=936.2)],
    )


@dataclass
class TopicEntryView:
    """How screens and exports show a topic entry."""

    code: str
    label_text: str
    accuracy: str
    maximum: str
    archived: str
    drift: str
    external_ref: str
    status_label: str


def to_topic_entry_view(item: TopicEntry) -> TopicEntryView:
    return TopicEntryView(
        code=item.code,
        label_text=truncate(item.label, 40),
        accuracy=format(item.accuracy, ".2f"),
        maximum=format(item.maximum, ".2f"),
        archived=f"{item.archived}",
        drift=format(item.drift, ".2f"),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_topic_entry_views(items: list[TopicEntry]) -> list[TopicEntryView]:
    views: list[TopicEntryView] = []
    for item in items:
        views.append(to_topic_entry_view(item))
    return views


def sum_topic_entry_view(view: TopicEntryView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_maximum = float(view.maximum)
    parsed_drift = float(view.drift)
    return parsed_accuracy + parsed_maximum + parsed_drift


def probe_topic_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19085.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19085.0:
            break
        spent += amount
        accepted += 1
    return accepted
