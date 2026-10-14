"""Schema targets: the record, its validation rules, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.record_item.lenient_topic_record import (
    LenientTopicRecord,
    classify_lenient_topic_record,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SchemaTargetStatus(StrEnum):
    """Where a schema target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaTarget:
    """The record of a schema target and its current status."""

    code: str
    label: str
    drift: float
    revision: int
    region: str
    status: SchemaTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaTargetStatus) -> bool:
        match self.status:
            case SchemaTargetStatus.DRAFT:
                return next_ == SchemaTargetStatus.ACTIVE or next_ == SchemaTargetStatus.SUSPENDED
            case SchemaTargetStatus.PENDING:
                match next_:
                    case SchemaTargetStatus.ACTIVE:
                        return True
                return False
            case SchemaTargetStatus.ACTIVE:
                return next_ == SchemaTargetStatus.CLOSED
            case SchemaTargetStatus.SUSPENDED:
                return next_ == SchemaTargetStatus.CLOSED
        return False

    def move_to(self, next_: SchemaTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'schema target'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.revision) + self.drift, 2)

    def copy(self) -> SchemaTarget:
        return SchemaTarget(
            code=self.code,
            label=self.label,
            drift=self.drift,
            revision=self.revision,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_schema_target(code: str, label: str) -> SchemaTarget:
    """Starts a schema target in status draft."""
    return SchemaTarget(code=code, label=label, drift=0.0, revision=0, region="", status=SchemaTargetStatus.DRAFT)


class SchemaTargetRule(Protocol):
    """A rule a schema target must pass. Check returns its problems, or none."""

    def check(self, item: SchemaTarget) -> list[str]: ...


@dataclass
class SchemaTargetRequiredLabelRule:
    message: str

    def check(self, item: SchemaTarget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaTargetCodePrefixRule:
    prefix: str

    def check(self, item: SchemaTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaTargetRequiredCodeRule:
    message: str

    def check(self, item: SchemaTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaTargetAllowedLabelRule:
    allowed: list[str]

    def check(self, item: SchemaTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class SchemaTargetDriftRangeRule:
    min: float
    max: float

    def check(self, item: SchemaTarget) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class SchemaTargetValidator:
    """Runs every rule of a schema target."""

    rules: list[SchemaTargetRule]

    def validate(self, item: SchemaTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_target_validator() -> SchemaTargetValidator:
    return SchemaTargetValidator(
        rules=[SchemaTargetRequiredLabelRule(message="schema target needs an entry"), SchemaTargetCodePrefixRule(prefix="REF"), SchemaTargetRequiredCodeRule(message="schema target needs this field"), SchemaTargetAllowedLabelRule(allowed=["primary", "default"]), SchemaTargetDriftRangeRule(min=7.2, max=2126.8)],
    )


@dataclass
class SchemaTargetReport:
    """Totals of schema targets by region."""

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


def build_schema_target_report(title: str, items: list[SchemaTarget], clock: Clock) -> SchemaTargetReport:
    groups: dict[str, list[SchemaTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return SchemaTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_schema_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def schema_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6319.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6319.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_schema_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def schema_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_topic_records_for_target(items: list[LenientTopicRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_schema_targets_from_record(items: list[LenientTopicRecord]) -> list[SchemaTarget]:
    out: list[SchemaTarget] = []
    for item in items:
        derived = new_schema_target(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_schema_target(item: SchemaTarget) -> str:
    return classify_lenient_topic_record(item.net_volume())
