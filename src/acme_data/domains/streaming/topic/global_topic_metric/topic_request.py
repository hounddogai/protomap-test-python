"""Topic requests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TopicRequestStatus(StrEnum):
    """Where a topic request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TopicRequest:
    """A topic request as the topic team keeps it."""

    code: str
    name: str
    currency: str
    archived: bool
    segment: str
    tags: list[str]
    summary: str
    channel: str
    limit: int
    status: TopicRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TopicRequestStatus) -> bool:
        match self.status:
            case TopicRequestStatus.PROPOSED:
                return next_ == TopicRequestStatus.REJECTED or next_ == TopicRequestStatus.WITHDRAWN
            case TopicRequestStatus.APPROVED:
                match next_:
                    case TopicRequestStatus.REJECTED:
                        return True
                return False
            case TopicRequestStatus.REJECTED:
                return next_ == TopicRequestStatus.WITHDRAWN
        return False

    def move_to(self, next_: TopicRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> TopicRequest:
        return TopicRequest(
            code=self.code,
            name=self.name,
            currency=self.currency,
            archived=self.archived,
            segment=self.segment,
            tags=self.tags,
            summary=self.summary,
            channel=self.channel,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_topic_request(code: str, name: str) -> TopicRequest:
    """Starts a topic request in status proposed."""
    return TopicRequest(
        code=code,
        name=name,
        currency="",
        archived=False,
        segment="",
        tags=[],
        summary="",
        channel="",
        limit=0,
        status=TopicRequestStatus.PROPOSED,
    )


class TopicRequestRule(Protocol):
    """A rule a topic request must pass. Check returns its problems, or none."""

    def check(self, item: TopicRequest) -> list[str]: ...


@dataclass
class TopicRequestRequiredCodeRule:
    message: str

    def check(self, item: TopicRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicRequestArchivedGuardRule:
    limit: int

    def check(self, item: TopicRequest) -> list[str]:
        if item.archived and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while archived"]
        return []


@dataclass
class TopicRequestTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TopicRequest) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TopicRequestCodeLengthRule:
    max_length: int

    def check(self, item: TopicRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicRequestValidator:
    """Runs every rule of a topic request."""

    rules: list[TopicRequestRule]

    def validate(self, item: TopicRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_request_validator() -> TopicRequestValidator:
    return TopicRequestValidator(
        rules=[TopicRequestRequiredCodeRule(message="topic request needs this field"), TopicRequestArchivedGuardRule(limit=120), TopicRequestTagsLimitRule(max_count=3600, banned=[]), TopicRequestCodeLengthRule(max_length=1000)],
    )


class TopicRequestModifier(Protocol):
    """One step of the topic request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicRequest, value: float) -> float: ...


@dataclass
class RoundingTopicRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTopicRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTopicRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicRequestEngine:
    """Runs the topic request steps in order and keeps a trace of each."""

    steps: list[TopicRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicRequest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_request_engine() -> TopicRequestEngine:
    return TopicRequestEngine(
        steps=[RoundingTopicRequestAdjuster(step=1.0), CapTopicRequestAdjuster(cap=34640.0), PercentTopicRequestAdjuster(percent=21.9)],
        trace=[],
        floor=0.2,
        ceiling=10110.8,
    )


def probe_topic_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_topic_request(score: float) -> str:
    """Names the band a topic request score falls in."""
    if score < 29.4:
        return "watch"
    if score < 47.8:
        return "medium"
    if score < 61.1:
        return "ok"
    return "elevated"
