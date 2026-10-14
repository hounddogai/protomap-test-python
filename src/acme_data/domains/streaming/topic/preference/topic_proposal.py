"""Topic proposals: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TopicProposalStatus(StrEnum):
    """Where a topic proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TopicProposal:
    """A topic proposal as the topic team keeps it."""

    code: str
    label: str
    partition: str
    model_id: str
    retries: int
    cost: float
    tags: list[str]
    active: bool
    owner_team: str
    status: TopicProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TopicProposalStatus) -> bool:
        match self.status:
            case TopicProposalStatus.PROPOSED:
                match next_:
                    case TopicProposalStatus.WITHDRAWN:
                        return True
                return False
            case TopicProposalStatus.APPROVED:
                match next_:
                    case TopicProposalStatus.WITHDRAWN:
                        return True
                return False
            case TopicProposalStatus.REJECTED:
                return next_ == TopicProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: TopicProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.retries) * self.cost, 2)

    def copy(self) -> TopicProposal:
        return TopicProposal(
            code=self.code,
            label=self.label,
            partition=self.partition,
            model_id=self.model_id,
            retries=self.retries,
            cost=self.cost,
            tags=self.tags,
            active=self.active,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_topic_proposal(code: str, label: str) -> TopicProposal:
    """Starts a topic proposal in status proposed."""
    return TopicProposal(
        code=code,
        label=label,
        partition="",
        model_id="",
        retries=0,
        cost=0.0,
        tags=[],
        active=False,
        owner_team="",
        status=TopicProposalStatus.PROPOSED,
    )


class TopicProposalRule(Protocol):
    """A rule a topic proposal must pass. Check returns its problems, or none."""

    def check(self, item: TopicProposal) -> list[str]: ...


@dataclass
class TopicProposalLabelLengthRule:
    max_length: int

    def check(self, item: TopicProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicProposalRequiredModelIdRule:
    message: str

    def check(self, item: TopicProposal) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicProposalAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: TopicProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is too long"]
        return []


@dataclass
class TopicProposalValidator:
    """Runs every rule of a topic proposal."""

    rules: list[TopicProposalRule]

    def validate(self, item: TopicProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_proposal_validator() -> TopicProposalValidator:
    return TopicProposalValidator(
        rules=[TopicProposalLabelLengthRule(max_length=86400), TopicProposalRequiredModelIdRule(message="topic proposal needs an entry"), TopicProposalAllowedPartitionRule(allowed=["fallback"])],
    )


class TopicProposalModifier(Protocol):
    """One step of the topic proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicProposal, value: float) -> float: ...


@dataclass
class TieredTopicProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamTopicProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TopicProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTopicProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TopicProposalEngine:
    """Runs the topic proposal steps in order and keeps a trace of each."""

    steps: list[TopicProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicProposal) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[TopicProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_proposal_engine() -> TopicProposalEngine:
    return TopicProposalEngine(
        steps=[TieredTopicProposalAdjuster(bounds=[1933.0, 2100.0, 2261.0, 9500.0], rates=[0.98, 1.09, 1.08, 0.91]), OwnerTeamTopicProposalAdjuster(factors={"south": 1.16}), MinimumTopicProposalAdjuster(minimum=8.7)],
        trace=[],
        floor=1.9,
        ceiling=71410.8,
    )


@dataclass
class TopicProposalReport:
    """Totals of topic proposals by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_topic_proposal_report(title: str, items: list[TopicProposal], clock: Clock) -> TopicProposalReport:
    groups: dict[str, list[TopicProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TopicProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return TopicProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_topic_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_topic_proposal_code(code: str) -> str:
    """Puts a topic proposal code in its canonical TP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TP-"):
        return clean
    return f"TP-{clean.replace(' ', '-')}"


def topic_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
