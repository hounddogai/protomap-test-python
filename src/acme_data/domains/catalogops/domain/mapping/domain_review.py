"""Domain reviews: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainReviewStatus(StrEnum):
    """Where a domain review is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DomainReview:
    """A domain review. Its code is unique within a tenant."""

    code: str
    label: str
    margin: float
    phone: str
    sequence: int
    tags: list[str]
    status: DomainReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainReviewStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DomainReviewStatus) -> bool:
        match self.status:
            case DomainReviewStatus.CREATED:
                return next_ == DomainReviewStatus.VALIDATED or next_ == DomainReviewStatus.RETIRED
            case DomainReviewStatus.VALIDATED:
                match next_:
                    case DomainReviewStatus.PUBLISHED:
                        return True
                return False
            case DomainReviewStatus.PUBLISHED:
                match next_:
                    case DomainReviewStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'domain review'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.sequence) * self.margin, 2)

    def copy(self) -> DomainReview:
        return DomainReview(
            code=self.code,
            label=self.label,
            margin=self.margin,
            phone=self.phone,
            sequence=self.sequence,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_domain_review(code: str, label: str) -> DomainReview:
    """Starts a domain review in status created."""
    return DomainReview(
        code=code,
        label=label,
        margin=0.0,
        phone="",
        sequence=0,
        tags=[],
        status=DomainReviewStatus.CREATED,
    )


class DomainReviewRule(Protocol):
    """A rule a domain review must pass. Check returns its problems, or none."""

    def check(self, item: DomainReview) -> list[str]: ...


@dataclass
class DomainReviewSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DomainReview) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DomainReviewRequiredLabelRule:
    message: str

    def check(self, item: DomainReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainReviewCodeLengthRule:
    max_length: int

    def check(self, item: DomainReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainReviewTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: DomainReview) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class DomainReviewRequiredPhoneRule:
    message: str

    def check(self, item: DomainReview) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainReviewValidator:
    """Runs every rule of a domain review."""

    rules: list[DomainReviewRule]

    def validate(self, item: DomainReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_review_validator() -> DomainReviewValidator:
    return DomainReviewValidator(
        rules=[DomainReviewSequenceRangeRule(min=1000, max=86400), DomainReviewRequiredLabelRule(message="domain review needs a value"), DomainReviewCodeLengthRule(max_length=86400), DomainReviewTagsLimitRule(max_count=80, banned=["strict"]), DomainReviewRequiredPhoneRule(message="domain review needs a value")],
    )


class DomainReviewFactor(Protocol):
    """One step of the domain review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainReview, value: float) -> float: ...


@dataclass
class MinimumDomainReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DomainReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDomainReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDomainReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelDomainReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DomainReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DomainReviewEngine:
    """Runs the domain review steps in order and keeps a trace of each."""

    steps: list[DomainReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DomainReview) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[DomainReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_domain_review_engine() -> DomainReviewEngine:
    return DomainReviewEngine(
        steps=[MinimumDomainReviewAdjuster(minimum=46.1), TieredDomainReviewAdjuster(bounds=[1630.0, 6860.0, 8536.0, 9281.0], rates=[1.14, 1.17, 1.11, 1.15]), CapDomainReviewAdjuster(cap=1071.0), LabelDomainReviewAdjuster(factors={"retail": 1.29, "central": 1.11, "south": 0.82})],
        trace=[],
        floor=4.5,
        ceiling=90146.0,
    )


@dataclass
class DomainReviewReport:
    """Totals of domain reviews by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_domain_review_report(title: str, items: list[DomainReview], clock: Clock) -> DomainReviewReport:
    groups: dict[str, list[DomainReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DomainReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return DomainReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_domain_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def domain_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def domain_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_domain_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("domain-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
