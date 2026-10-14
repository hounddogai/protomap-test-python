"""Fallback topic claims: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.baseline.default_topic_baseline import (
    DefaultTopicBaseline,
    classify_default_topic_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackTopicClaimStatus(StrEnum):
    """Where a fallback topic claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackTopicClaim:
    """One fallback topic claim, with what the planners need to act on it."""

    code: str
    name: str
    contact_email: str
    revision: int
    starts_at: int
    updated_at: int
    dataset_id: str
    ceiling: float
    status: FallbackTopicClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackTopicClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackTopicClaimStatus) -> bool:
        match self.status:
            case FallbackTopicClaimStatus.NEW:
                return next_ == FallbackTopicClaimStatus.QUEUED
            case FallbackTopicClaimStatus.QUEUED:
                match next_:
                    case FallbackTopicClaimStatus.DONE:
                        return True
                return False
            case FallbackTopicClaimStatus.RUNNING:
                match next_:
                    case FallbackTopicClaimStatus.DONE:
                        return True
                return False
            case FallbackTopicClaimStatus.DONE:
                return next_ == FallbackTopicClaimStatus.FAILED
        return False

    def move_to(self, next_: FallbackTopicClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback topic claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'fallback topic claim'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.starts_at) - float(self.revision), 2)

    def copy(self) -> FallbackTopicClaim:
        return FallbackTopicClaim(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            revision=self.revision,
            starts_at=self.starts_at,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_topic_claim(code: str, name: str) -> FallbackTopicClaim:
    """Starts a fallback topic claim in status new."""
    return FallbackTopicClaim(
        code=code,
        name=name,
        contact_email="",
        revision=0,
        starts_at=0,
        updated_at=0,
        dataset_id="",
        ceiling=0.0,
        status=FallbackTopicClaimStatus.NEW,
    )


class FallbackTopicClaimRule(Protocol):
    """A rule a fallback topic claim must pass. Check returns its problems, or none."""

    def check(self, item: FallbackTopicClaim) -> list[str]: ...


@dataclass
class FallbackTopicClaimRequiredDatasetIdRule:
    message: str

    def check(self, item: FallbackTopicClaim) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackTopicClaimRequiredNameRule:
    message: str

    def check(self, item: FallbackTopicClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackTopicClaimCeilingRangeRule:
    min: float
    max: float

    def check(self, item: FallbackTopicClaim) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class FallbackTopicClaimRequiredContactEmailRule:
    message: str

    def check(self, item: FallbackTopicClaim) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackTopicClaimCodeLengthRule:
    max_length: int

    def check(self, item: FallbackTopicClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackTopicClaimValidator:
    """Runs every rule of a fallback topic claim."""

    rules: list[FallbackTopicClaimRule]

    def validate(self, item: FallbackTopicClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackTopicClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackTopicClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_topic_claim_validator() -> FallbackTopicClaimValidator:
    return FallbackTopicClaimValidator(
        rules=[FallbackTopicClaimRequiredDatasetIdRule(message="fallback topic claim needs an entry"), FallbackTopicClaimRequiredNameRule(message="fallback topic claim needs a value"), FallbackTopicClaimCeilingRangeRule(min=4.1, max=1002.6), FallbackTopicClaimRequiredContactEmailRule(message="fallback topic claim needs an entry"), FallbackTopicClaimCodeLengthRule(max_length=32)],
    )


@dataclass
class FallbackTopicClaimReport:
    """Totals of fallback topic claims by name."""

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


def build_fallback_topic_claim_report(
    title: str,
    items: list[FallbackTopicClaim],
    clock: Clock,
) -> FallbackTopicClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackTopicClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_topic_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_topic_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 10087.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 10087.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_topic_claim_code(code: str) -> str:
    """Puts a fallback topic claim code in its canonical FTC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FTC-"):
        return clean
    return f"FTC-{clean.replace(' ', '-')}"


def summarize_default_topic_baselines_for_claim(items: list[DefaultTopicBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_fallback_topic_claims_from_baseline(items: list[DefaultTopicBaseline]) -> list[FallbackTopicClaim]:
    out: list[FallbackTopicClaim] = []
    for item in items:
        derived = new_fallback_topic_claim(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_fallback_topic_claim(item: FallbackTopicClaim) -> str:
    return classify_default_topic_baseline(item.projected_load())
