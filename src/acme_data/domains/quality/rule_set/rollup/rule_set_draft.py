"""Rule set drafts: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RuleSetDraftStatus(StrEnum):
    """Where a rule set draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RuleSetDraft:
    """A rule set draft. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    country: str
    external_ref: str
    column: str
    label: str
    pinned: bool
    budget: float
    status: RuleSetDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RuleSetDraftStatus) -> bool:
        match self.status:
            case RuleSetDraftStatus.NEW:
                match next_:
                    case RuleSetDraftStatus.RUNNING:
                        return True
                return False
            case RuleSetDraftStatus.QUEUED:
                match next_:
                    case RuleSetDraftStatus.FAILED:
                        return True
                return False
            case RuleSetDraftStatus.RUNNING:
                match next_:
                    case RuleSetDraftStatus.DONE | RuleSetDraftStatus.FAILED:
                        return True
                return False
            case RuleSetDraftStatus.DONE:
                return next_ == RuleSetDraftStatus.FAILED
        return False

    def move_to(self, next_: RuleSetDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'rule set draft'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.budget * float(self.version), 2)

    def copy(self) -> RuleSetDraft:
        return RuleSetDraft(
            code=self.code,
            name=self.name,
            version=self.version,
            country=self.country,
            external_ref=self.external_ref,
            column=self.column,
            label=self.label,
            pinned=self.pinned,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rule_set_draft(code: str, name: str) -> RuleSetDraft:
    """Starts a rule set draft in status new."""
    return RuleSetDraft(
        code=code,
        name=name,
        version=0,
        country="",
        external_ref="",
        column="",
        label="",
        pinned=False,
        budget=0.0,
        status=RuleSetDraftStatus.NEW,
    )


class RuleSetDraftRule(Protocol):
    """A rule a rule set draft must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetDraft) -> list[str]: ...


@dataclass
class RuleSetDraftExternalRefLengthRule:
    max_length: int

    def check(self, item: RuleSetDraft) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetDraftNameLengthRule:
    max_length: int

    def check(self, item: RuleSetDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetDraftRequiredExternalRefRule:
    message: str

    def check(self, item: RuleSetDraft) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetDraftCountryLengthRule:
    max_length: int

    def check(self, item: RuleSetDraft) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetDraftAllowedColumnRule:
    allowed: list[str]

    def check(self, item: RuleSetDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is below minimum"]
        return []


@dataclass
class RuleSetDraftValidator:
    """Runs every rule of a rule set draft."""

    rules: list[RuleSetDraftRule]

    def validate(self, item: RuleSetDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_draft_validator() -> RuleSetDraftValidator:
    return RuleSetDraftValidator(
        rules=[RuleSetDraftExternalRefLengthRule(max_length=1000), RuleSetDraftNameLengthRule(max_length=1000), RuleSetDraftRequiredExternalRefRule(message="rule set draft needs an entry"), RuleSetDraftCountryLengthRule(max_length=86400), RuleSetDraftAllowedColumnRule(allowed=["fallback", "lenient", "scheduled"])],
    )


class RuleSetDraftAdjuster(Protocol):
    """One step of the rule set draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetDraft, value: float) -> float: ...


@dataclass
class FlaggedRuleSetDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRuleSetDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryRuleSetDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RuleSetDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RuleSetDraftBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: RuleSetDraft, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class RoundingRuleSetDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RuleSetDraftEngine:
    """Runs the rule set draft steps in order and keeps a trace of each."""

    steps: list[RuleSetDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetDraft) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_draft_engine(flags: Registry) -> RuleSetDraftEngine:
    return RuleSetDraftEngine(
        steps=[FlaggedRuleSetDraftAdjuster(flags=flags, flag="rule-set-draft-tiered", percent=-5.1), PercentRuleSetDraftAdjuster(percent=9.9), CountryRuleSetDraftAdjuster(factors={"retail": 0.78, "north": 1.05}), RuleSetDraftBudgetOffsetAdjuster(weight=0.62), RoundingRuleSetDraftAdjuster(step=5.0)],
        trace=[],
        floor=2.2,
        ceiling=85012.6,
    )


@dataclass
class RuleSetDraftView:
    """How screens and exports show a rule set draft."""

    code: str
    name: str
    version: str
    country: str
    external_ref: str
    column: str
    label: str
    pinned_text: str
    budget: str
    status_label: str


def to_rule_set_draft_view(item: RuleSetDraft) -> RuleSetDraftView:
    return RuleSetDraftView(
        code=item.code,
        name=truncate(item.name, 80),
        version=str(item.version),
        country=item.country,
        external_ref=item.external_ref,
        column=item.column,
        label=item.label,
        pinned_text=f"{item.pinned}",
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_draft_views(items: list[RuleSetDraft]) -> list[RuleSetDraftView]:
    views: list[RuleSetDraftView] = []
    for item in items:
        views.append(to_rule_set_draft_view(item))
    return views


def sum_rule_set_draft_view(view: RuleSetDraftView) -> float:
    parsed_version = int(view.version)
    parsed_budget = float(view.budget)
    return float(parsed_version) + parsed_budget


def merge_rule_set_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rule_set_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
