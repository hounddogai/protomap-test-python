"""Default variant records: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultVariantRecordStatus(StrEnum):
    """Where a default variant record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultVariantRecord:
    """A default variant record. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    currency: str
    batch_size: int
    starts_at: int
    tags: list[str]
    owner_team: str
    revision: int
    status: DefaultVariantRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultVariantRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultVariantRecordStatus) -> bool:
        match self.status:
            case DefaultVariantRecordStatus.NEW:
                match next_:
                    case DefaultVariantRecordStatus.QUEUED:
                        return True
                return False
            case DefaultVariantRecordStatus.QUEUED:
                return next_ == DefaultVariantRecordStatus.RUNNING or next_ == DefaultVariantRecordStatus.FAILED
            case DefaultVariantRecordStatus.RUNNING:
                match next_:
                    case DefaultVariantRecordStatus.DONE | DefaultVariantRecordStatus.FAILED:
                        return True
                return False
            case DefaultVariantRecordStatus.DONE:
                return next_ == DefaultVariantRecordStatus.FAILED
        return False

    def move_to(self, next_: DefaultVariantRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default variant record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.revision) - float(self.starts_at), 2)

    def copy(self) -> DefaultVariantRecord:
        return DefaultVariantRecord(
            code=self.code,
            label=self.label,
            version=self.version,
            currency=self.currency,
            batch_size=self.batch_size,
            starts_at=self.starts_at,
            tags=self.tags,
            owner_team=self.owner_team,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_variant_record(code: str, label: str) -> DefaultVariantRecord:
    """Starts a default variant record in status new."""
    return DefaultVariantRecord(
        code=code,
        label=label,
        version=0,
        currency="",
        batch_size=0,
        starts_at=0,
        tags=[],
        owner_team="",
        revision=0,
        status=DefaultVariantRecordStatus.NEW,
    )


class DefaultVariantRecordRule(Protocol):
    """A rule a default variant record must pass. Check returns its problems, or none."""

    def check(self, item: DefaultVariantRecord) -> list[str]: ...


@dataclass
class DefaultVariantRecordCurrencyLengthRule:
    max_length: int

    def check(self, item: DefaultVariantRecord) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultVariantRecordTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: DefaultVariantRecord) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class DefaultVariantRecordRequiredOwnerTeamRule:
    message: str

    def check(self, item: DefaultVariantRecord) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultVariantRecordLabelLengthRule:
    max_length: int

    def check(self, item: DefaultVariantRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultVariantRecordValidator:
    """Runs every rule of a default variant record."""

    rules: list[DefaultVariantRecordRule]

    def validate(self, item: DefaultVariantRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultVariantRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultVariantRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_variant_record_validator() -> DefaultVariantRecordValidator:
    return DefaultVariantRecordValidator(
        rules=[DefaultVariantRecordCurrencyLengthRule(max_length=64), DefaultVariantRecordTagsLimitRule(max_count=64, banned=["global", "capped"]), DefaultVariantRecordRequiredOwnerTeamRule(message="default variant record needs a value"), DefaultVariantRecordLabelLengthRule(max_length=32)],
    )


@dataclass
class DefaultVariantRecordReport:
    """Totals of default variant records by owner team."""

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


def build_default_variant_record_report(
    title: str,
    items: list[DefaultVariantRecord],
    clock: Clock,
) -> DefaultVariantRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultVariantRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_variant_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62069.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62069.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_variant_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_default_variant_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-variant-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
