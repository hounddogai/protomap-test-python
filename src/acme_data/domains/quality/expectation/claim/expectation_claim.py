"""Expectation claims: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.batch.adaptive_check_run_review import adaptive_check_run_review_bucket
from acme_data.domains.quality.check_run.batch.check_run_rule import CheckRunRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationClaimStatus(StrEnum):
    """Where a expectation claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ExpectationClaim:
    """The record of a expectation claim and its current status."""

    code: str
    name: str
    active: bool
    limit: int
    phone: str
    attempts: int
    bytes_scanned: int
    freshness_hours: int
    version: int
    title: str
    updated_at: int
    status: ExpectationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ExpectationClaimStatus) -> bool:
        match self.status:
            case ExpectationClaimStatus.IDLE:
                match next_:
                    case ExpectationClaimStatus.WARMING | ExpectationClaimStatus.DRAINING:
                        return True
                return False
            case ExpectationClaimStatus.WARMING:
                return next_ == ExpectationClaimStatus.READY or next_ == ExpectationClaimStatus.STOPPED
            case ExpectationClaimStatus.READY:
                match next_:
                    case ExpectationClaimStatus.DRAINING | ExpectationClaimStatus.STOPPED:
                        return True
                return False
            case ExpectationClaimStatus.DRAINING:
                return next_ == ExpectationClaimStatus.STOPPED
        return False

    def move_to(self, next_: ExpectationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(float(self.attempts) - float(self.freshness_hours), 2)

    def copy(self) -> ExpectationClaim:
        return ExpectationClaim(
            code=self.code,
            name=self.name,
            active=self.active,
            limit=self.limit,
            phone=self.phone,
            attempts=self.attempts,
            bytes_scanned=self.bytes_scanned,
            freshness_hours=self.freshness_hours,
            version=self.version,
            title=self.title,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_expectation_claim(code: str, name: str) -> ExpectationClaim:
    """Starts a expectation claim in status idle."""
    return ExpectationClaim(
        code=code,
        name=name,
        active=False,
        limit=0,
        phone="",
        attempts=0,
        bytes_scanned=0,
        freshness_hours=0,
        version=0,
        title="",
        updated_at=0,
        status=ExpectationClaimStatus.IDLE,
    )


class ExpectationClaimRule(Protocol):
    """A rule a expectation claim must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationClaim) -> list[str]: ...


@dataclass
class ExpectationClaimRequiredCodeRule:
    message: str

    def check(self, item: ExpectationClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExpectationClaimCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationClaimBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationClaim) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ExpectationClaimActiveGuardRule:
    limit: int

    def check(self, item: ExpectationClaim) -> list[str]:
        if item.active and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while active"]
        return []


@dataclass
class ExpectationClaimValidator:
    """Runs every rule of a expectation claim."""

    rules: list[ExpectationClaimRule]

    def validate(self, item: ExpectationClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExpectationClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_claim_validator() -> ExpectationClaimValidator:
    return ExpectationClaimValidator(
        rules=[ExpectationClaimRequiredCodeRule(message="expectation claim needs a value"), ExpectationClaimCodeLengthRule(max_length=80), ExpectationClaimBytesScannedRangeRule(min=80, max=3600), ExpectationClaimActiveGuardRule(limit=120)],
    )


class ExpectationClaimFactor(Protocol):
    """One step of the expectation claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationClaim, value: float) -> float: ...


@dataclass
class RoundingExpectationClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapExpectationClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExpectationClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedExpectationClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExpectationClaimEngine:
    """Runs the expectation claim steps in order and keeps a trace of each."""

    steps: list[ExpectationClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExpectationClaim) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_expectation_claim_engine(flags: Registry) -> ExpectationClaimEngine:
    return ExpectationClaimEngine(
        steps=[RoundingExpectationClaimAdjuster(step=1.0), CapExpectationClaimAdjuster(cap=16646.0), FlaggedExpectationClaimAdjuster(flags=flags, flag="expectation-claim-weighted", percent=8.7)],
        trace=[],
        floor=0.2,
        ceiling=69105.2,
    )


@dataclass
class ExpectationClaimView:
    """How screens and exports show a expectation claim."""

    code_text: str
    name: str
    active_text: str
    limit: str
    phone_text: str
    attempts: str
    bytes_scanned: str
    freshness_hours: str
    version: str
    title: str
    updated_at: str
    status_label: str


def to_expectation_claim_view(item: ExpectationClaim) -> ExpectationClaimView:
    return ExpectationClaimView(
        code_text=item.code,
        name=item.name,
        active_text=f"{item.active}",
        limit=str(item.limit),
        phone_text=item.phone,
        attempts=str(item.attempts),
        bytes_scanned=str(item.bytes_scanned),
        freshness_hours=str(item.freshness_hours),
        version=str(item.version),
        title=item.title,
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_expectation_claim_views(items: list[ExpectationClaim]) -> list[ExpectationClaimView]:
    views: list[ExpectationClaimView] = []
    for item in items:
        views.append(to_expectation_claim_view(item))
    return views


def sum_expectation_claim_view(view: ExpectationClaimView) -> float:
    parsed_limit = int(view.limit)
    parsed_attempts = int(view.attempts)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_limit) + float(parsed_attempts) + float(parsed_bytes_scanned)


@dataclass
class ExpectationClaimReport:
    """Totals of expectation claims by name."""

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


def build_expectation_claim_report(
    title: str,
    items: list[ExpectationClaim],
    clock: Clock,
) -> ExpectationClaimReport:
    groups: dict[str, list[ExpectationClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExpectationClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ExpectationClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_expectation_claim_code(code: str) -> str:
    """Puts a expectation claim code in its canonical EC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EC-"):
        return clean
    return f"EC-{clean.replace(' ', '-')}"


def merge_expectation_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_check_run_rules_for_claim(items: list[CheckRunRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_expectation_claims_from_rule(items: list[CheckRunRule]) -> list[ExpectationClaim]:
    out: list[ExpectationClaim] = []
    for item in items:
        derived = new_expectation_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_expectation_claim(item: ExpectationClaim) -> str:
    return adaptive_check_run_review_bucket(item.projected_load())
