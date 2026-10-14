"""Legacy expectation templates: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyExpectationTemplateStatus(StrEnum):
    """Where a legacy expectation template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyExpectationTemplate:
    """One legacy expectation template, with what the planners need to act on it."""

    code: str
    label: str
    drift: float
    feature_name: str
    channel: str
    locale: str
    status: LegacyExpectationTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExpectationTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyExpectationTemplateStatus) -> bool:
        match self.status:
            case LegacyExpectationTemplateStatus.CREATED:
                return next_ == LegacyExpectationTemplateStatus.PUBLISHED or next_ == LegacyExpectationTemplateStatus.RETIRED
            case LegacyExpectationTemplateStatus.VALIDATED:
                match next_:
                    case LegacyExpectationTemplateStatus.PUBLISHED | LegacyExpectationTemplateStatus.RETIRED:
                        return True
                return False
            case LegacyExpectationTemplateStatus.PUBLISHED:
                return next_ == LegacyExpectationTemplateStatus.RETIRED
        return False

    def move_to(self, next_: LegacyExpectationTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy expectation template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> LegacyExpectationTemplate:
        return LegacyExpectationTemplate(
            code=self.code,
            label=self.label,
            drift=self.drift,
            feature_name=self.feature_name,
            channel=self.channel,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_expectation_template(code: str, label: str) -> LegacyExpectationTemplate:
    """Starts a legacy expectation template in status created."""
    return LegacyExpectationTemplate(
        code=code,
        label=label,
        drift=0.0,
        feature_name="",
        channel="",
        locale="",
        status=LegacyExpectationTemplateStatus.CREATED,
    )


class LegacyExpectationTemplateRule(Protocol):
    """A rule a legacy expectation template must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExpectationTemplate) -> list[str]: ...


@dataclass
class LegacyExpectationTemplateRequiredLabelRule:
    message: str

    def check(self, item: LegacyExpectationTemplate) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExpectationTemplateCodeLengthRule:
    max_length: int

    def check(self, item: LegacyExpectationTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExpectationTemplateCodePrefixRule:
    prefix: str

    def check(self, item: LegacyExpectationTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyExpectationTemplateFeatureNameLengthRule:
    max_length: int

    def check(self, item: LegacyExpectationTemplate) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExpectationTemplateValidator:
    """Runs every rule of a legacy expectation template."""

    rules: list[LegacyExpectationTemplateRule]

    def validate(self, item: LegacyExpectationTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExpectationTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExpectationTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_expectation_template_validator() -> LegacyExpectationTemplateValidator:
    return LegacyExpectationTemplateValidator(
        rules=[LegacyExpectationTemplateRequiredLabelRule(message="legacy expectation template needs an entry"), LegacyExpectationTemplateCodeLengthRule(max_length=32), LegacyExpectationTemplateCodePrefixRule(prefix="ACM"), LegacyExpectationTemplateFeatureNameLengthRule(max_length=1000)],
    )


@dataclass
class LegacyExpectationTemplateView:
    """How screens and exports show a legacy expectation template."""

    code_text: str
    label: str
    drift_text: str
    feature_name: str
    channel: str
    locale: str
    status_label: str


def to_legacy_expectation_template_view(item: LegacyExpectationTemplate) -> LegacyExpectationTemplateView:
    return LegacyExpectationTemplateView(
        code_text=truncate(item.code, 64),
        label=item.label,
        drift_text=format(item.drift, ".2f"),
        feature_name=item.feature_name,
        channel=truncate(item.channel, 80),
        locale=truncate(item.locale, 40),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_expectation_template_views(
    items: list[LegacyExpectationTemplate],
) -> list[LegacyExpectationTemplateView]:
    views: list[LegacyExpectationTemplateView] = []
    for item in items:
        views.append(to_legacy_expectation_template_view(item))
    return views


def sum_legacy_expectation_template_view(view: LegacyExpectationTemplateView) -> float:
    parsed_drift = float(view.drift_text)
    return parsed_drift


def classify_legacy_expectation_template(score: float) -> str:
    """Names the band a legacy expectation template score falls in."""
    if score < 25.4:
        return "medium"
    if score < 53.9:
        return "watch"
    if score < 59.8:
        return "low"
    if score < 94.6:
        return "minimal"
    return "elevated"


def probe_legacy_expectation_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-expectation-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_expectation_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
