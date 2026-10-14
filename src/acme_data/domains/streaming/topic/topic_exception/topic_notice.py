"""Topic notices: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TopicNoticeStatus(StrEnum):
    """Where a topic notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TopicNotice:
    """A topic notice. Its code is unique within a tenant."""

    code: str
    label: str
    contact_email: str
    locale: str
    country: str
    amount: float
    status: TopicNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TopicNoticeStatus) -> bool:
        match self.status:
            case TopicNoticeStatus.NEW:
                match next_:
                    case TopicNoticeStatus.FAILED:
                        return True
                return False
            case TopicNoticeStatus.QUEUED:
                match next_:
                    case TopicNoticeStatus.RUNNING:
                        return True
                return False
            case TopicNoticeStatus.RUNNING:
                return next_ == TopicNoticeStatus.FAILED
            case TopicNoticeStatus.DONE:
                match next_:
                    case TopicNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> TopicNotice:
        return TopicNotice(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            locale=self.locale,
            country=self.country,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_topic_notice(code: str, label: str) -> TopicNotice:
    """Starts a topic notice in status new."""
    return TopicNotice(
        code=code,
        label=label,
        contact_email="",
        locale="",
        country="",
        amount=0.0,
        status=TopicNoticeStatus.NEW,
    )


class TopicNoticeRule(Protocol):
    """A rule a topic notice must pass. Check returns its problems, or none."""

    def check(self, item: TopicNotice) -> list[str]: ...


@dataclass
class TopicNoticeLocaleLengthRule:
    max_length: int

    def check(self, item: TopicNotice) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicNoticeRequiredLabelRule:
    message: str

    def check(self, item: TopicNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicNoticeCodePrefixRule:
    prefix: str

    def check(self, item: TopicNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TopicNoticeValidator:
    """Runs every rule of a topic notice."""

    rules: list[TopicNoticeRule]

    def validate(self, item: TopicNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_notice_validator() -> TopicNoticeValidator:
    return TopicNoticeValidator(
        rules=[TopicNoticeLocaleLengthRule(max_length=64), TopicNoticeRequiredLabelRule(message="topic notice needs a value"), TopicNoticeCodePrefixRule(prefix="ACM")],
    )


class TopicNoticeFactor(Protocol):
    """One step of the topic notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicNotice, value: float) -> float: ...


@dataclass
class PercentTopicNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicNoticeAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: TopicNotice, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class LocaleTopicNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: TopicNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTopicNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTopicNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumTopicNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TopicNoticeEngine:
    """Runs the topic notice steps in order and keeps a trace of each."""

    steps: list[TopicNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TopicNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_topic_notice_engine() -> TopicNoticeEngine:
    return TopicNoticeEngine(
        steps=[PercentTopicNoticeAdjuster(percent=1.4), TopicNoticeAmountOffsetAdjuster(weight=1.26), LocaleTopicNoticeAdjuster(factors={"south": 0.82}), RoundingTopicNoticeAdjuster(step=0.1), TieredTopicNoticeAdjuster(bounds=[7731.0, 7929.0], rates=[0.96, 1.0]), MinimumTopicNoticeAdjuster(minimum=18.4)],
        trace=[],
        floor=4.7,
        ceiling=37328.7,
    )


@dataclass
class TopicNoticeView:
    """How screens and exports show a topic notice."""

    code: str
    label: str
    contact_email: str
    locale_text: str
    country: str
    amount: str
    status_label: str


def to_topic_notice_view(item: TopicNotice) -> TopicNoticeView:
    return TopicNoticeView(
        code=item.code,
        label=item.label,
        contact_email=item.contact_email,
        locale_text=item.locale,
        country=item.country,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_topic_notice_views(items: list[TopicNotice]) -> list[TopicNoticeView]:
    views: list[TopicNoticeView] = []
    for item in items:
        views.append(to_topic_notice_view(item))
    return views


def sum_topic_notice_view(view: TopicNoticeView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


def classify_topic_notice(score: float) -> str:
    """Names the band a topic notice score falls in."""
    if score < 52.1:
        return "medium"
    if score < 99.8:
        return "critical"
    return "minimal"


def normalize_topic_notice_code(code: str) -> str:
    """Puts a topic notice code in its canonical TN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TN-"):
        return clean
    return f"TN-{clean.replace(' ', '-')}"


def topic_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43913.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43913.0:
            break
        spent += amount
        accepted += 1
    return accepted
