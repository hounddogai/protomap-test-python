"""Rolling backfill claims: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.ledger.primary_throttle_ledger import (
    PrimaryThrottleLedger,
    classify_primary_throttle_ledger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingBackfillClaimStatus(StrEnum):
    """Where a rolling backfill claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingBackfillClaim:
    """The record of a rolling backfill claim and its current status."""

    code: str
    title: str
    description: str
    contact_email: str
    sample_rate: float
    drift: float
    batch_size: int
    capacity: int
    null_ratio: float
    name: str
    status: RollingBackfillClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingBackfillClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingBackfillClaimStatus) -> bool:
        match self.status:
            case RollingBackfillClaimStatus.REQUESTED:
                match next_:
                    case RollingBackfillClaimStatus.REVOKED:
                        return True
                return False
            case RollingBackfillClaimStatus.GRANTED:
                return next_ == RollingBackfillClaimStatus.REVOKED or next_ == RollingBackfillClaimStatus.EXPIRED
            case RollingBackfillClaimStatus.REVOKED:
                return next_ == RollingBackfillClaimStatus.EXPIRED
        return False

    def move_to(self, next_: RollingBackfillClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling backfill claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_value(self) -> float:
        return round(self.drift * float(self.batch_size), 2)

    def copy(self) -> RollingBackfillClaim:
        return RollingBackfillClaim(
            code=self.code,
            title=self.title,
            description=self.description,
            contact_email=self.contact_email,
            sample_rate=self.sample_rate,
            drift=self.drift,
            batch_size=self.batch_size,
            capacity=self.capacity,
            null_ratio=self.null_ratio,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_backfill_claim(code: str, title: str) -> RollingBackfillClaim:
    """Starts a rolling backfill claim in status requested."""
    return RollingBackfillClaim(
        code=code,
        title=title,
        description="",
        contact_email="",
        sample_rate=0.0,
        drift=0.0,
        batch_size=0,
        capacity=0,
        null_ratio=0.0,
        name="",
        status=RollingBackfillClaimStatus.REQUESTED,
    )


class RollingBackfillClaimRule(Protocol):
    """A rule a rolling backfill claim must pass. Check returns its problems, or none."""

    def check(self, item: RollingBackfillClaim) -> list[str]: ...


@dataclass
class RollingBackfillClaimDescriptionLengthRule:
    max_length: int

    def check(self, item: RollingBackfillClaim) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingBackfillClaimContactEmailLengthRule:
    max_length: int

    def check(self, item: RollingBackfillClaim) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingBackfillClaimBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RollingBackfillClaim) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingBackfillClaimRequiredDescriptionRule:
    message: str

    def check(self, item: RollingBackfillClaim) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBackfillClaimRequiredContactEmailRule:
    message: str

    def check(self, item: RollingBackfillClaim) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingBackfillClaimSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingBackfillClaim) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingBackfillClaimValidator:
    """Runs every rule of a rolling backfill claim."""

    rules: list[RollingBackfillClaimRule]

    def validate(self, item: RollingBackfillClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingBackfillClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingBackfillClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_backfill_claim_validator() -> RollingBackfillClaimValidator:
    return RollingBackfillClaimValidator(
        rules=[RollingBackfillClaimDescriptionLengthRule(max_length=1000), RollingBackfillClaimContactEmailLengthRule(max_length=3600), RollingBackfillClaimBatchSizeRangeRule(min=64, max=3600), RollingBackfillClaimRequiredDescriptionRule(message="rolling backfill claim needs an entry"), RollingBackfillClaimRequiredContactEmailRule(message="rolling backfill claim needs a value"), RollingBackfillClaimSampleRateRangeRule(min=0.5, max=1495.9)],
    )


class RollingBackfillClaimFactor(Protocol):
    """One step of the rolling backfill claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingBackfillClaim, value: float) -> float: ...


@dataclass
class TieredRollingBackfillClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingBackfillClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingBackfillClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingBackfillClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleRollingBackfillClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingBackfillClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRollingBackfillClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingBackfillClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingBackfillClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingBackfillClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRollingBackfillClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingBackfillClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingBackfillClaimEngine:
    """Runs the rolling backfill claim steps in order and keeps a trace of each."""

    steps: list[RollingBackfillClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingBackfillClaim) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[RollingBackfillClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_backfill_claim_engine() -> RollingBackfillClaimEngine:
    return RollingBackfillClaimEngine(
        steps=[TieredRollingBackfillClaimAdjuster(bounds=[2606.0, 8488.0, 9883.0], rates=[1.1, 0.99, 0.89]), MinimumRollingBackfillClaimAdjuster(minimum=31.2), TitleRollingBackfillClaimAdjuster(factors={"online": 0.92, "retail": 0.85, "east": 1.04}), CapRollingBackfillClaimAdjuster(cap=32583.0), RoundingRollingBackfillClaimAdjuster(step=1.0), PercentRollingBackfillClaimAdjuster(percent=21.3)],
        trace=[],
        floor=1.2,
        ceiling=82014.8,
    )


@dataclass
class RollingBackfillClaimView:
    """How screens and exports show a rolling backfill claim."""

    code: str
    title_text: str
    description: str
    contact_email_text: str
    sample_rate_text: str
    drift: str
    batch_size: str
    capacity: str
    null_ratio_text: str
    name: str
    status_label: str


def to_rolling_backfill_claim_view(item: RollingBackfillClaim) -> RollingBackfillClaimView:
    return RollingBackfillClaimView(
        code=item.code,
        title_text=truncate(item.title, 80),
        description=item.description,
        contact_email_text=truncate(item.contact_email, 120),
        sample_rate_text=format(item.sample_rate, ".2f"),
        drift=format(item.drift, ".2f"),
        batch_size=str(item.batch_size),
        capacity=str(item.capacity),
        null_ratio_text=format(item.null_ratio, ".2f"),
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_backfill_claim_views(items: list[RollingBackfillClaim]) -> list[RollingBackfillClaimView]:
    views: list[RollingBackfillClaimView] = []
    for item in items:
        views.append(to_rolling_backfill_claim_view(item))
    return views


def sum_rolling_backfill_claim_view(view: RollingBackfillClaimView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_drift = float(view.drift)
    parsed_batch_size = int(view.batch_size)
    return parsed_sample_rate + parsed_drift + float(parsed_batch_size)


@dataclass
class RollingBackfillClaimReport:
    """Totals of rolling backfill claims by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_rolling_backfill_claim_report(
    title: str,
    items: list[RollingBackfillClaim],
    clock: Clock,
) -> RollingBackfillClaimReport:
    groups: dict[str, list[RollingBackfillClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingBackfillClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return RollingBackfillClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_backfill_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_backfill_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_primary_throttle_ledgers_for_claim(items: list[PrimaryThrottleLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_rolling_backfill_claims_from_ledger(items: list[PrimaryThrottleLedger]) -> list[RollingBackfillClaim]:
    out: list[RollingBackfillClaim] = []
    for item in items:
        derived = new_rolling_backfill_claim(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_rolling_backfill_claim(item: RollingBackfillClaim) -> str:
    return classify_primary_throttle_ledger(item.net_value())
