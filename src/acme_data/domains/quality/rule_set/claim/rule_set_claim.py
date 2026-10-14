"""Rule set claims: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetClaimStatus(StrEnum):
    """Where a rule set claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RuleSetClaim:
    """A rule set claim. Its code is unique within a tenant."""

    code: str
    title: str
    ceiling: float
    region: str
    notes: str
    retries: int
    minimum: float
    feature_name: str
    status: RuleSetClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RuleSetClaimStatus) -> bool:
        match self.status:
            case RuleSetClaimStatus.OPEN:
                match next_:
                    case RuleSetClaimStatus.RESOLVED:
                        return True
                return False
            case RuleSetClaimStatus.IN_REVIEW:
                return next_ == RuleSetClaimStatus.ARCHIVED
            case RuleSetClaimStatus.RESOLVED:
                return next_ == RuleSetClaimStatus.REOPENED or next_ == RuleSetClaimStatus.ARCHIVED
            case RuleSetClaimStatus.REOPENED:
                match next_:
                    case RuleSetClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(float(self.retries) * self.minimum, 2)

    def copy(self) -> RuleSetClaim:
        return RuleSetClaim(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            region=self.region,
            notes=self.notes,
            retries=self.retries,
            minimum=self.minimum,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rule_set_claim(code: str, title: str) -> RuleSetClaim:
    """Starts a rule set claim in status open."""
    return RuleSetClaim(
        code=code,
        title=title,
        ceiling=0.0,
        region="",
        notes="",
        retries=0,
        minimum=0.0,
        feature_name="",
        status=RuleSetClaimStatus.OPEN,
    )


class RuleSetClaimRule(Protocol):
    """A rule a rule set claim must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetClaim) -> list[str]: ...


@dataclass
class RuleSetClaimAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RuleSetClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class RuleSetClaimMinimumRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetClaim) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetClaimRequiredNotesRule:
    message: str

    def check(self, item: RuleSetClaim) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetClaimCeilingRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetClaim) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class RuleSetClaimValidator:
    """Runs every rule of a rule set claim."""

    rules: list[RuleSetClaimRule]

    def validate(self, item: RuleSetClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_claim_validator() -> RuleSetClaimValidator:
    return RuleSetClaimValidator(
        rules=[RuleSetClaimAllowedTitleRule(allowed=[]), RuleSetClaimMinimumRangeRule(min=1.8, max=1277.1), RuleSetClaimRequiredNotesRule(message="rule set claim needs a value"), RuleSetClaimCeilingRangeRule(min=8.8, max=2875.6)],
    )


class RuleSetClaimModifier(Protocol):
    """One step of the rule set claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetClaim, value: float) -> float: ...


@dataclass
class MinimumRuleSetClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRuleSetClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionRuleSetClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RuleSetClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRuleSetClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RuleSetClaimRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: RuleSetClaim, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RuleSetClaimEngine:
    """Runs the rule set claim steps in order and keeps a trace of each."""

    steps: list[RuleSetClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetClaim) -> float:
        current = item.weighted_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_claim_engine() -> RuleSetClaimEngine:
    return RuleSetClaimEngine(
        steps=[MinimumRuleSetClaimAdjuster(minimum=37.1), RoundingRuleSetClaimAdjuster(step=0.1), RegionRuleSetClaimAdjuster(factors={"east": 1.09}), CapRuleSetClaimAdjuster(cap=8039.0), RuleSetClaimRetriesOffsetAdjuster(weight=1.55)],
        trace=[],
        floor=1.8,
        ceiling=73294.6,
    )


@dataclass
class RuleSetClaimView:
    """How screens and exports show a rule set claim."""

    code: str
    title: str
    ceiling_text: str
    region_text: str
    notes: str
    retries: str
    minimum: str
    feature_name_text: str
    status_label: str


def to_rule_set_claim_view(item: RuleSetClaim) -> RuleSetClaimView:
    return RuleSetClaimView(
        code=item.code,
        title=item.title,
        ceiling_text=format(item.ceiling, ".2f"),
        region_text=truncate(item.region, 120),
        notes=item.notes,
        retries=str(item.retries),
        minimum=format(item.minimum, ".2f"),
        feature_name_text=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_claim_views(items: list[RuleSetClaim]) -> list[RuleSetClaimView]:
    views: list[RuleSetClaimView] = []
    for item in items:
        views.append(to_rule_set_claim_view(item))
    return views


def sum_rule_set_claim_view(view: RuleSetClaimView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_retries = int(view.retries)
    parsed_minimum = float(view.minimum)
    return parsed_ceiling + float(parsed_retries) + parsed_minimum


@dataclass
class RuleSetClaimReport:
    """Totals of rule set claims by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rule_set_claim_report(title: str, items: list[RuleSetClaim], clock: Clock) -> RuleSetClaimReport:
    groups: dict[str, list[RuleSetClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return RuleSetClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rule_set_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rule-set-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def rule_set_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37470.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37470.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rule_set_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
