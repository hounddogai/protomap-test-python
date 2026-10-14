"""Default incident policies: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultIncidentPolicyStatus(StrEnum):
    """Where a default incident policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultIncidentPolicy:
    """The record of a default incident policy and its current status."""

    code: str
    title: str
    schema_version: int
    label: str
    expires_at: int
    ceiling: float
    tags: list[str]
    status: DefaultIncidentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultIncidentPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultIncidentPolicyStatus) -> bool:
        match self.status:
            case DefaultIncidentPolicyStatus.OPEN:
                return next_ == DefaultIncidentPolicyStatus.RESOLVED
            case DefaultIncidentPolicyStatus.IN_REVIEW:
                return next_ == DefaultIncidentPolicyStatus.REOPENED
            case DefaultIncidentPolicyStatus.RESOLVED:
                match next_:
                    case DefaultIncidentPolicyStatus.REOPENED | DefaultIncidentPolicyStatus.ARCHIVED:
                        return True
                return False
            case DefaultIncidentPolicyStatus.REOPENED:
                match next_:
                    case DefaultIncidentPolicyStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultIncidentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default incident policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.expires_at) * self.ceiling, 2)

    def copy(self) -> DefaultIncidentPolicy:
        return DefaultIncidentPolicy(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            label=self.label,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_incident_policy(code: str, title: str) -> DefaultIncidentPolicy:
    """Starts a default incident policy in status open."""
    return DefaultIncidentPolicy(
        code=code,
        title=title,
        schema_version=0,
        label="",
        expires_at=0,
        ceiling=0.0,
        tags=[],
        status=DefaultIncidentPolicyStatus.OPEN,
    )


class DefaultIncidentPolicyRule(Protocol):
    """A rule a default incident policy must pass. Check returns its problems, or none."""

    def check(self, item: DefaultIncidentPolicy) -> list[str]: ...


@dataclass
class DefaultIncidentPolicyTitleLengthRule:
    max_length: int

    def check(self, item: DefaultIncidentPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIncidentPolicyCodeLengthRule:
    max_length: int

    def check(self, item: DefaultIncidentPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIncidentPolicyRequiredCodeRule:
    message: str

    def check(self, item: DefaultIncidentPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultIncidentPolicyLabelLengthRule:
    max_length: int

    def check(self, item: DefaultIncidentPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIncidentPolicyTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: DefaultIncidentPolicy) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class DefaultIncidentPolicyValidator:
    """Runs every rule of a default incident policy."""

    rules: list[DefaultIncidentPolicyRule]

    def validate(self, item: DefaultIncidentPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultIncidentPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultIncidentPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_incident_policy_validator() -> DefaultIncidentPolicyValidator:
    return DefaultIncidentPolicyValidator(
        rules=[DefaultIncidentPolicyTitleLengthRule(max_length=16), DefaultIncidentPolicyCodeLengthRule(max_length=120), DefaultIncidentPolicyRequiredCodeRule(message="default incident policy needs this field"), DefaultIncidentPolicyLabelLengthRule(max_length=64), DefaultIncidentPolicyTagsLimitRule(max_count=64, banned=["primary"])],
    )


class DefaultIncidentPolicyModifier(Protocol):
    """One step of the default incident policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultIncidentPolicy, value: float) -> float: ...


@dataclass
class TieredDefaultIncidentPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultIncidentPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleDefaultIncidentPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultIncidentPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultIncidentPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultIncidentPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultIncidentPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultIncidentPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultIncidentPolicyExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: DefaultIncidentPolicy, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class DefaultIncidentPolicyEngine:
    """Runs the default incident policy steps in order and keeps a trace of each."""

    steps: list[DefaultIncidentPolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultIncidentPolicy) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultIncidentPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_incident_policy_engine(flags: Registry) -> DefaultIncidentPolicyEngine:
    return DefaultIncidentPolicyEngine(
        steps=[TieredDefaultIncidentPolicyAdjuster(bounds=[485.0, 2133.0, 4743.0, 7776.0], rates=[1.06, 1.01, 1.01, 0.96]), TitleDefaultIncidentPolicyAdjuster(factors={"north": 1.39, "south": 0.75}), FlaggedDefaultIncidentPolicyAdjuster(flags=flags, flag="default-incident-policy-default", percent=-0.4), MinimumDefaultIncidentPolicyAdjuster(minimum=0.8), DefaultIncidentPolicyExpiresAtOffsetAdjuster(weight=1.43)],
        trace=[],
        floor=2.2,
        ceiling=42601.3,
    )


@dataclass
class DefaultIncidentPolicyView:
    """How screens and exports show a default incident policy."""

    code_text: str
    title: str
    schema_version: str
    label: str
    expires_at_text: str
    ceiling_text: str
    status_label: str


def to_default_incident_policy_view(item: DefaultIncidentPolicy) -> DefaultIncidentPolicyView:
    return DefaultIncidentPolicyView(
        code_text=item.code,
        title=item.title,
        schema_version=str(item.schema_version),
        label=item.label,
        expires_at_text=str(item.expires_at),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_incident_policy_views(items: list[DefaultIncidentPolicy]) -> list[DefaultIncidentPolicyView]:
    views: list[DefaultIncidentPolicyView] = []
    for item in items:
        views.append(to_default_incident_policy_view(item))
    return views


def sum_default_incident_policy_view(view: DefaultIncidentPolicyView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_expires_at = int(view.expires_at_text)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_schema_version) + float(parsed_expires_at) + parsed_ceiling


def default_incident_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def probe_default_incident_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-incident-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
