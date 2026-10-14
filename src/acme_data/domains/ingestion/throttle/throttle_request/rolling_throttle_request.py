"""Rolling throttle requests: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.backfill_forecast.lenient_backfill_forecast import (
    lenient_backfill_forecast_weight,
)
from acme_data.domains.ingestion.backfill.backfill_forecast.rolling_backfill_rule import RollingBackfillRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingThrottleRequestStatus(StrEnum):
    """Where a rolling throttle request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingThrottleRequest:
    """A rolling throttle request as the throttle team keeps it."""

    code: str
    label: str
    pinned: bool
    owner_team: str
    revision: int
    expires_at: int
    limit: int
    status: RollingThrottleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingThrottleRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingThrottleRequestStatus) -> bool:
        match self.status:
            case RollingThrottleRequestStatus.CREATED:
                match next_:
                    case RollingThrottleRequestStatus.VALIDATED:
                        return True
                return False
            case RollingThrottleRequestStatus.VALIDATED:
                return next_ == RollingThrottleRequestStatus.PUBLISHED
            case RollingThrottleRequestStatus.PUBLISHED:
                return next_ == RollingThrottleRequestStatus.RETIRED
        return False

    def move_to(self, next_: RollingThrottleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling throttle request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'rolling throttle request'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.expires_at) * float(self.revision), 2)

    def copy(self) -> RollingThrottleRequest:
        return RollingThrottleRequest(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            owner_team=self.owner_team,
            revision=self.revision,
            expires_at=self.expires_at,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_throttle_request(code: str, label: str) -> RollingThrottleRequest:
    """Starts a rolling throttle request in status created."""
    return RollingThrottleRequest(
        code=code,
        label=label,
        pinned=False,
        owner_team="",
        revision=0,
        expires_at=0,
        limit=0,
        status=RollingThrottleRequestStatus.CREATED,
    )


class RollingThrottleRequestRule(Protocol):
    """A rule a rolling throttle request must pass. Check returns its problems, or none."""

    def check(self, item: RollingThrottleRequest) -> list[str]: ...


@dataclass
class RollingThrottleRequestRequiredOwnerTeamRule:
    message: str

    def check(self, item: RollingThrottleRequest) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingThrottleRequestRequiredCodeRule:
    message: str

    def check(self, item: RollingThrottleRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingThrottleRequestLabelLengthRule:
    max_length: int

    def check(self, item: RollingThrottleRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingThrottleRequestLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingThrottleRequest) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingThrottleRequestPinnedGuardRule:
    limit: int

    def check(self, item: RollingThrottleRequest) -> list[str]:
        if item.pinned and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while pinned"]
        return []


@dataclass
class RollingThrottleRequestValidator:
    """Runs every rule of a rolling throttle request."""

    rules: list[RollingThrottleRequestRule]

    def validate(self, item: RollingThrottleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingThrottleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingThrottleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_throttle_request_validator() -> RollingThrottleRequestValidator:
    return RollingThrottleRequestValidator(
        rules=[RollingThrottleRequestRequiredOwnerTeamRule(message="rolling throttle request needs this field"), RollingThrottleRequestRequiredCodeRule(message="rolling throttle request needs this field"), RollingThrottleRequestLabelLengthRule(max_length=1000), RollingThrottleRequestLimitRangeRule(min=80, max=1000), RollingThrottleRequestPinnedGuardRule(limit=64)],
    )


@dataclass
class RollingThrottleRequestView:
    """How screens and exports show a rolling throttle request."""

    code: str
    label: str
    pinned_text: str
    owner_team: str
    revision_text: str
    expires_at: str
    limit: str
    status_label: str


def to_rolling_throttle_request_view(item: RollingThrottleRequest) -> RollingThrottleRequestView:
    return RollingThrottleRequestView(
        code=truncate(item.code, 120),
        label=item.label,
        pinned_text=f"{item.pinned}",
        owner_team=item.owner_team,
        revision_text=str(item.revision),
        expires_at=str(item.expires_at),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_throttle_request_views(items: list[RollingThrottleRequest]) -> list[RollingThrottleRequestView]:
    views: list[RollingThrottleRequestView] = []
    for item in items:
        views.append(to_rolling_throttle_request_view(item))
    return views


def sum_rolling_throttle_request_view(view: RollingThrottleRequestView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_expires_at = int(view.expires_at)
    parsed_limit = int(view.limit)
    return float(parsed_revision) + float(parsed_expires_at) + float(parsed_limit)


@dataclass
class RollingThrottleRequestReport:
    """Totals of rolling throttle requests by owner team."""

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


def build_rolling_throttle_request_report(
    title: str,
    items: list[RollingThrottleRequest],
    clock: Clock,
) -> RollingThrottleRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RollingThrottleRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rolling_throttle_request(score: float) -> str:
    """Names the band a rolling throttle request score falls in."""
    if score < 48.6:
        return "low"
    if score < 53.1:
        return "high"
    if score < 57.2:
        return "elevated"
    if score < 64.8:
        return "medium"
    return "minimal"


def merge_rolling_throttle_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_throttle_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_rolling_throttle_request_code(code: str) -> str:
    """Puts a rolling throttle request code in its canonical RTR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTR-"):
        return clean
    return f"RTR-{clean.replace(' ', '-')}"


def summarize_rolling_backfill_rules_for_request(items: list[RollingBackfillRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_throttle_requests_from_rule(items: list[RollingBackfillRule]) -> list[RollingThrottleRequest]:
    out: list[RollingThrottleRequest] = []
    for item in items:
        derived = new_rolling_throttle_request(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_rolling_throttle_request(item: RollingThrottleRequest) -> float:
    return lenient_backfill_forecast_weight(8, True)
