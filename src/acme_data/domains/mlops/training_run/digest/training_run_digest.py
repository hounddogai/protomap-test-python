"""Training run digests: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunDigestStatus(StrEnum):
    """Where a training run digest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TrainingRunDigest:
    """The record of a training run digest and its current status."""

    code: str
    label: str
    dataset_id: str
    floor_value: float
    pinned: bool
    status: TrainingRunDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunDigestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunDigestStatus) -> bool:
        match self.status:
            case TrainingRunDigestStatus.CREATED:
                return next_ == TrainingRunDigestStatus.VALIDATED
            case TrainingRunDigestStatus.VALIDATED:
                match next_:
                    case TrainingRunDigestStatus.PUBLISHED | TrainingRunDigestStatus.RETIRED:
                        return True
                return False
            case TrainingRunDigestStatus.PUBLISHED:
                return next_ == TrainingRunDigestStatus.RETIRED
        return False

    def move_to(self, next_: TrainingRunDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.floor_value

    def copy(self) -> TrainingRunDigest:
        return TrainingRunDigest(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            floor_value=self.floor_value,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_training_run_digest(code: str, label: str) -> TrainingRunDigest:
    """Starts a training run digest in status created."""
    return TrainingRunDigest(
        code=code,
        label=label,
        dataset_id="",
        floor_value=0.0,
        pinned=False,
        status=TrainingRunDigestStatus.CREATED,
    )


class TrainingRunDigestRule(Protocol):
    """A rule a training run digest must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunDigest) -> list[str]: ...


@dataclass
class TrainingRunDigestLabelLengthRule:
    max_length: int

    def check(self, item: TrainingRunDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunDigestPinnedGuardRule:
    limit: float

    def check(self, item: TrainingRunDigest) -> list[str]:
        if item.pinned and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while pinned"]
        return []


@dataclass
class TrainingRunDigestRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunDigestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TrainingRunDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class TrainingRunDigestRequiredDatasetIdRule:
    message: str

    def check(self, item: TrainingRunDigest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunDigestCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunDigestValidator:
    """Runs every rule of a training run digest."""

    rules: list[TrainingRunDigestRule]

    def validate(self, item: TrainingRunDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_digest_validator() -> TrainingRunDigestValidator:
    return TrainingRunDigestValidator(
        rules=[TrainingRunDigestLabelLengthRule(max_length=255), TrainingRunDigestPinnedGuardRule(limit=4.8), TrainingRunDigestRequiredCodeRule(message="training run digest needs an entry"), TrainingRunDigestAllowedLabelRule(allowed=["weighted", "default"]), TrainingRunDigestRequiredDatasetIdRule(message="training run digest needs this field"), TrainingRunDigestCodeLengthRule(max_length=120)],
    )


@dataclass
class TrainingRunDigestReport:
    """Totals of training run digests by label."""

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


def build_training_run_digest_report(
    title: str,
    items: list[TrainingRunDigest],
    clock: Clock,
) -> TrainingRunDigestReport:
    groups: dict[str, list[TrainingRunDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return TrainingRunDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_training_run_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_training_run_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
