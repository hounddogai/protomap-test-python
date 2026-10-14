"""Adaptive check run claims: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveCheckRunClaimStatus(StrEnum):
    """Where a adaptive check run claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveCheckRunClaim:
    """A adaptive check run claim. Its code is unique within a tenant."""

    code: str
    label: str
    capacity: int
    summary: str
    region: str
    timezone: str
    job_id: str
    partition: str
    score: float
    tags: list[str]
    grace_days: int
    status: AdaptiveCheckRunClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveCheckRunClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveCheckRunClaimStatus) -> bool:
        match self.status:
            case AdaptiveCheckRunClaimStatus.REQUESTED:
                match next_:
                    case AdaptiveCheckRunClaimStatus.GRANTED | AdaptiveCheckRunClaimStatus.REVOKED:
                        return True
                return False
            case AdaptiveCheckRunClaimStatus.GRANTED:
                match next_:
                    case AdaptiveCheckRunClaimStatus.EXPIRED:
                        return True
                return False
            case AdaptiveCheckRunClaimStatus.REVOKED:
                match next_:
                    case AdaptiveCheckRunClaimStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveCheckRunClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive check run claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.capacity) + self.score, 2)

    def copy(self) -> AdaptiveCheckRunClaim:
        return AdaptiveCheckRunClaim(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            summary=self.summary,
            region=self.region,
            timezone=self.timezone,
            job_id=self.job_id,
            partition=self.partition,
            score=self.score,
            tags=self.tags,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_check_run_claim(code: str, label: str) -> AdaptiveCheckRunClaim:
    """Starts a adaptive check run claim in status requested."""
    return AdaptiveCheckRunClaim(
        code=code,
        label=label,
        capacity=0,
        summary="",
        region="",
        timezone="",
        job_id="",
        partition="",
        score=0.0,
        tags=[],
        grace_days=0,
        status=AdaptiveCheckRunClaimStatus.REQUESTED,
    )


class AdaptiveCheckRunClaimRule(Protocol):
    """A rule a adaptive check run claim must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveCheckRunClaim) -> list[str]: ...


@dataclass
class AdaptiveCheckRunClaimRequiredRegionRule:
    message: str

    def check(self, item: AdaptiveCheckRunClaim) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCheckRunClaimLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveCheckRunClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveCheckRunClaimAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: AdaptiveCheckRunClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is below minimum"]
        return []


@dataclass
class AdaptiveCheckRunClaimCapacityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveCheckRunClaim) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveCheckRunClaimRequiredSummaryRule:
    message: str

    def check(self, item: AdaptiveCheckRunClaim) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveCheckRunClaimValidator:
    """Runs every rule of a adaptive check run claim."""

    rules: list[AdaptiveCheckRunClaimRule]

    def validate(self, item: AdaptiveCheckRunClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveCheckRunClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveCheckRunClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_check_run_claim_validator() -> AdaptiveCheckRunClaimValidator:
    return AdaptiveCheckRunClaimValidator(
        rules=[AdaptiveCheckRunClaimRequiredRegionRule(message="adaptive check run claim needs this field"), AdaptiveCheckRunClaimLabelLengthRule(max_length=16), AdaptiveCheckRunClaimAllowedJobIdRule(allowed=["scheduled"]), AdaptiveCheckRunClaimCapacityRangeRule(min=16, max=120), AdaptiveCheckRunClaimRequiredSummaryRule(message="adaptive check run claim needs an entry")],
    )


@dataclass
class AdaptiveCheckRunClaimView:
    """How screens and exports show a adaptive check run claim."""

    code_text: str
    label: str
    capacity_text: str
    summary: str
    region: str
    timezone: str
    job_id: str
    partition: str
    score: str
    grace_days: str
    status_label: str


def to_adaptive_check_run_claim_view(item: AdaptiveCheckRunClaim) -> AdaptiveCheckRunClaimView:
    return AdaptiveCheckRunClaimView(
        code_text=truncate(item.code, 64),
        label=item.label,
        capacity_text=str(item.capacity),
        summary=item.summary,
        region=item.region,
        timezone=item.timezone,
        job_id=item.job_id,
        partition=truncate(item.partition, 80),
        score=format(item.score, ".2f"),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_check_run_claim_views(items: list[AdaptiveCheckRunClaim]) -> list[AdaptiveCheckRunClaimView]:
    views: list[AdaptiveCheckRunClaimView] = []
    for item in items:
        views.append(to_adaptive_check_run_claim_view(item))
    return views


def sum_adaptive_check_run_claim_view(view: AdaptiveCheckRunClaimView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_score = float(view.score)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_capacity) + parsed_score + float(parsed_grace_days)


@dataclass
class AdaptiveCheckRunClaimReport:
    """Totals of adaptive check run claims by region."""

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


def build_adaptive_check_run_claim_report(
    title: str,
    items: list[AdaptiveCheckRunClaim],
    clock: Clock,
) -> AdaptiveCheckRunClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveCheckRunClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_check_run_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13102.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13102.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_check_run_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_adaptive_check_run_claim(score: float) -> str:
    """Names the band a adaptive check run claim score falls in."""
    if score < 40.6:
        return "low"
    if score < 52.9:
        return "high"
    if score < 66.3:
        return "ok"
    if score < 79.3:
        return "elevated"
    return "watch"


def normalize_adaptive_check_run_claim_code(code: str) -> str:
    """Puts a adaptive check run claim code in its canonical ACRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ACRC-"):
        return clean
    return f"ACRC-{clean.replace(' ', '-')}"
