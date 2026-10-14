"""Classification digests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationDigestStatus(StrEnum):
    """Where a classification digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ClassificationDigest:
    """The record of a classification digest and its current status."""

    code: str
    name: str
    description: str
    label: str
    batch_size: int
    minimum: float
    status: ClassificationDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ClassificationDigestStatus) -> bool:
        match self.status:
            case ClassificationDigestStatus.DRAFT:
                return next_ == ClassificationDigestStatus.PENDING
            case ClassificationDigestStatus.PENDING:
                return next_ == ClassificationDigestStatus.ACTIVE or next_ == ClassificationDigestStatus.SUSPENDED
            case ClassificationDigestStatus.ACTIVE:
                match next_:
                    case ClassificationDigestStatus.SUSPENDED | ClassificationDigestStatus.CLOSED:
                        return True
                return False
            case ClassificationDigestStatus.SUSPENDED:
                match next_:
                    case ClassificationDigestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_total(self) -> float:
        return round(float(self.batch_size) * self.minimum, 2)

    def copy(self) -> ClassificationDigest:
        return ClassificationDigest(
            code=self.code,
            name=self.name,
            description=self.description,
            label=self.label,
            batch_size=self.batch_size,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_classification_digest(code: str, name: str) -> ClassificationDigest:
    """Starts a classification digest in status draft."""
    return ClassificationDigest(
        code=code,
        name=name,
        description="",
        label="",
        batch_size=0,
        minimum=0.0,
        status=ClassificationDigestStatus.DRAFT,
    )


class ClassificationDigestRule(Protocol):
    """A rule a classification digest must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationDigest) -> list[str]: ...


@dataclass
class ClassificationDigestRequiredNameRule:
    message: str

    def check(self, item: ClassificationDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationDigestAllowedNameRule:
    allowed: list[str]

    def check(self, item: ClassificationDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class ClassificationDigestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationDigest) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationDigestNameLengthRule:
    max_length: int

    def check(self, item: ClassificationDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationDigestLabelLengthRule:
    max_length: int

    def check(self, item: ClassificationDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationDigestValidator:
    """Runs every rule of a classification digest."""

    rules: list[ClassificationDigestRule]

    def validate(self, item: ClassificationDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_digest_validator() -> ClassificationDigestValidator:
    return ClassificationDigestValidator(
        rules=[ClassificationDigestRequiredNameRule(message="classification digest needs an entry"), ClassificationDigestAllowedNameRule(allowed=["legacy"]), ClassificationDigestMinimumRangeRule(min=8.6, max=2991.9), ClassificationDigestNameLengthRule(max_length=16), ClassificationDigestLabelLengthRule(max_length=3600)],
    )


class ClassificationDigestAdjuster(Protocol):
    """One step of the classification digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationDigest, value: float) -> float: ...


@dataclass
class CapClassificationDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentClassificationDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedClassificationDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameClassificationDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ClassificationDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredClassificationDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ClassificationDigestEngine:
    """Runs the classification digest steps in order and keeps a trace of each."""

    steps: list[ClassificationDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationDigest) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_digest_engine(flags: Registry) -> ClassificationDigestEngine:
    return ClassificationDigestEngine(
        steps=[CapClassificationDigestAdjuster(cap=38928.0), PercentClassificationDigestAdjuster(percent=8.9), FlaggedClassificationDigestAdjuster(flags=flags, flag="classification-digest-scheduled", percent=0.8), NameClassificationDigestAdjuster(factors={"east": 0.82, "online": 0.81}), TieredClassificationDigestAdjuster(bounds=[968.0, 3214.0, 5875.0], rates=[0.93, 0.96, 0.85])],
        trace=[],
        floor=3.0,
        ceiling=72011.3,
    )


@dataclass
class ClassificationDigestView:
    """How screens and exports show a classification digest."""

    code: str
    name: str
    description_text: str
    label_text: str
    batch_size: str
    minimum_text: str
    status_label: str


def to_classification_digest_view(item: ClassificationDigest) -> ClassificationDigestView:
    return ClassificationDigestView(
        code=item.code,
        name=item.name,
        description_text=item.description,
        label_text=item.label,
        batch_size=str(item.batch_size),
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_digest_views(items: list[ClassificationDigest]) -> list[ClassificationDigestView]:
    views: list[ClassificationDigestView] = []
    for item in items:
        views.append(to_classification_digest_view(item))
    return views


def sum_classification_digest_view(view: ClassificationDigestView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_minimum = float(view.minimum_text)
    return float(parsed_batch_size) + parsed_minimum


@dataclass
class ClassificationDigestReport:
    """Totals of classification digests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_classification_digest_report(
    title: str,
    items: list[ClassificationDigest],
    clock: Clock,
) -> ClassificationDigestReport:
    groups: dict[str, list[ClassificationDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ClassificationDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_classification_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classification_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_classification_digest_code(code: str) -> str:
    """Puts a classification digest code in its canonical CD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CD-"):
        return clean
    return f"CD-{clean.replace(' ', '-')}"


def probe_classification_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
