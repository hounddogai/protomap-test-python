"""Default budget overrides: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.notice.primary_budget_override import PrimaryBudgetOverride
from acme_data.domains.costops.budget.notice.rolling_budget_draft import normalize_rolling_budget_draft_code
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultBudgetOverrideStatus(StrEnum):
    """Where a default budget override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultBudgetOverride:
    """The record of a default budget override and its current status."""

    code: str
    name: str
    region: str
    locale: str
    contact_email: str
    phone: str
    tags: list[str]
    label: str
    amount: float
    status: DefaultBudgetOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultBudgetOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultBudgetOverrideStatus) -> bool:
        match self.status:
            case DefaultBudgetOverrideStatus.IDLE:
                match next_:
                    case DefaultBudgetOverrideStatus.STOPPED:
                        return True
                return False
            case DefaultBudgetOverrideStatus.WARMING:
                return next_ == DefaultBudgetOverrideStatus.STOPPED
            case DefaultBudgetOverrideStatus.READY:
                return next_ == DefaultBudgetOverrideStatus.DRAINING or next_ == DefaultBudgetOverrideStatus.STOPPED
            case DefaultBudgetOverrideStatus.DRAINING:
                match next_:
                    case DefaultBudgetOverrideStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultBudgetOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default budget override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> DefaultBudgetOverride:
        return DefaultBudgetOverride(
            code=self.code,
            name=self.name,
            region=self.region,
            locale=self.locale,
            contact_email=self.contact_email,
            phone=self.phone,
            tags=self.tags,
            label=self.label,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_budget_override(code: str, name: str) -> DefaultBudgetOverride:
    """Starts a default budget override in status idle."""
    return DefaultBudgetOverride(
        code=code,
        name=name,
        region="",
        locale="",
        contact_email="",
        phone="",
        tags=[],
        label="",
        amount=0.0,
        status=DefaultBudgetOverrideStatus.IDLE,
    )


class DefaultBudgetOverrideRule(Protocol):
    """A rule a default budget override must pass. Check returns its problems, or none."""

    def check(self, item: DefaultBudgetOverride) -> list[str]: ...


@dataclass
class DefaultBudgetOverrideRequiredRegionRule:
    message: str

    def check(self, item: DefaultBudgetOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultBudgetOverrideLocaleLengthRule:
    max_length: int

    def check(self, item: DefaultBudgetOverride) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBudgetOverrideRequiredNameRule:
    message: str

    def check(self, item: DefaultBudgetOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultBudgetOverrideCodePrefixRule:
    prefix: str

    def check(self, item: DefaultBudgetOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultBudgetOverrideCodeLengthRule:
    max_length: int

    def check(self, item: DefaultBudgetOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBudgetOverrideRegionLengthRule:
    max_length: int

    def check(self, item: DefaultBudgetOverride) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBudgetOverrideValidator:
    """Runs every rule of a default budget override."""

    rules: list[DefaultBudgetOverrideRule]

    def validate(self, item: DefaultBudgetOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultBudgetOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultBudgetOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_budget_override_validator() -> DefaultBudgetOverrideValidator:
    return DefaultBudgetOverrideValidator(
        rules=[DefaultBudgetOverrideRequiredRegionRule(message="default budget override needs an entry"), DefaultBudgetOverrideLocaleLengthRule(max_length=16), DefaultBudgetOverrideRequiredNameRule(message="default budget override needs a value"), DefaultBudgetOverrideCodePrefixRule(prefix="OPS"), DefaultBudgetOverrideCodeLengthRule(max_length=80), DefaultBudgetOverrideRegionLengthRule(max_length=64)],
    )


@dataclass
class DefaultBudgetOverrideView:
    """How screens and exports show a default budget override."""

    code: str
    name: str
    region: str
    locale: str
    contact_email: str
    phone_text: str
    label: str
    amount: str
    status_label: str


def to_default_budget_override_view(item: DefaultBudgetOverride) -> DefaultBudgetOverrideView:
    return DefaultBudgetOverrideView(
        code=truncate(item.code, 64),
        name=item.name,
        region=item.region,
        locale=item.locale,
        contact_email=item.contact_email,
        phone_text=item.phone,
        label=item.label,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_budget_override_views(items: list[DefaultBudgetOverride]) -> list[DefaultBudgetOverrideView]:
    views: list[DefaultBudgetOverrideView] = []
    for item in items:
        views.append(to_default_budget_override_view(item))
    return views


def sum_default_budget_override_view(view: DefaultBudgetOverrideView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


def classify_default_budget_override(score: float) -> str:
    """Names the band a default budget override score falls in."""
    if score < 43.7:
        return "elevated"
    if score < 49.6:
        return "medium"
    return "minimal"


def default_budget_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1551.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1551.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_default_budget_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-budget-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_budget_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_primary_budget_overrides_for_override(items: list[PrimaryBudgetOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_budget_overrides_from_override(
    items: list[PrimaryBudgetOverride],
) -> list[DefaultBudgetOverride]:
    out: list[DefaultBudgetOverride] = []
    for item in items:
        derived = new_default_budget_override(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def merge_default_budget_override(item: DefaultBudgetOverride) -> str:
    return normalize_rolling_budget_draft_code(item.code)
