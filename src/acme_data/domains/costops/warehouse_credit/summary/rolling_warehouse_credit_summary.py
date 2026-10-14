"""Rolling warehouse credit summaries: the record, its validation rules, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.batch.chargeback_batch import ChargebackBatch
from acme_data.domains.costops.chargeback.batch.chargeback_schedule import chargeback_schedule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingWarehouseCreditSummaryStatus(StrEnum):
    """Where a rolling warehouse credit summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingWarehouseCreditSummary:
    """The record of a rolling warehouse credit summary and its current status."""

    code: str
    title: str
    owner_team: str
    name: str
    updated_at: int
    channel: str
    dataset_id: str
    status: RollingWarehouseCreditSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingWarehouseCreditSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingWarehouseCreditSummaryStatus) -> bool:
        match self.status:
            case RollingWarehouseCreditSummaryStatus.REQUESTED:
                return next_ == RollingWarehouseCreditSummaryStatus.GRANTED or next_ == RollingWarehouseCreditSummaryStatus.REVOKED
            case RollingWarehouseCreditSummaryStatus.GRANTED:
                match next_:
                    case RollingWarehouseCreditSummaryStatus.REVOKED:
                        return True
                return False
            case RollingWarehouseCreditSummaryStatus.REVOKED:
                match next_:
                    case RollingWarehouseCreditSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingWarehouseCreditSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling warehouse credit summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> RollingWarehouseCreditSummary:
        return RollingWarehouseCreditSummary(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            name=self.name,
            updated_at=self.updated_at,
            channel=self.channel,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_warehouse_credit_summary(code: str, title: str) -> RollingWarehouseCreditSummary:
    """Starts a rolling warehouse credit summary in status requested."""
    return RollingWarehouseCreditSummary(
        code=code,
        title=title,
        owner_team="",
        name="",
        updated_at=0,
        channel="",
        dataset_id="",
        status=RollingWarehouseCreditSummaryStatus.REQUESTED,
    )


class RollingWarehouseCreditSummaryRule(Protocol):
    """A rule a rolling warehouse credit summary must pass. Check returns its problems, or none."""

    def check(self, item: RollingWarehouseCreditSummary) -> list[str]: ...


@dataclass
class RollingWarehouseCreditSummaryNameLengthRule:
    max_length: int

    def check(self, item: RollingWarehouseCreditSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingWarehouseCreditSummaryCodePrefixRule:
    prefix: str

    def check(self, item: RollingWarehouseCreditSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingWarehouseCreditSummaryUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingWarehouseCreditSummary) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingWarehouseCreditSummaryRequiredCodeRule:
    message: str

    def check(self, item: RollingWarehouseCreditSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingWarehouseCreditSummaryValidator:
    """Runs every rule of a rolling warehouse credit summary."""

    rules: list[RollingWarehouseCreditSummaryRule]

    def validate(self, item: RollingWarehouseCreditSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingWarehouseCreditSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingWarehouseCreditSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_warehouse_credit_summary_validator() -> RollingWarehouseCreditSummaryValidator:
    return RollingWarehouseCreditSummaryValidator(
        rules=[RollingWarehouseCreditSummaryNameLengthRule(max_length=120), RollingWarehouseCreditSummaryCodePrefixRule(prefix="REF"), RollingWarehouseCreditSummaryUpdatedAtRangeRule(min=80, max=86400), RollingWarehouseCreditSummaryRequiredCodeRule(message="rolling warehouse credit summary needs a value")],
    )


class RollingWarehouseCreditSummaryAdjuster(Protocol):
    """One step of the rolling warehouse credit summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingWarehouseCreditSummary, value: float) -> float: ...


@dataclass
class PercentRollingWarehouseCreditSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingWarehouseCreditSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamRollingWarehouseCreditSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RollingWarehouseCreditSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingWarehouseCreditSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingWarehouseCreditSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingWarehouseCreditSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingWarehouseCreditSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingWarehouseCreditSummaryEngine:
    """Runs the rolling warehouse credit summary steps in order and keeps a trace of each."""

    steps: list[RollingWarehouseCreditSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingWarehouseCreditSummary) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RollingWarehouseCreditSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_warehouse_credit_summary_engine() -> RollingWarehouseCreditSummaryEngine:
    return RollingWarehouseCreditSummaryEngine(
        steps=[PercentRollingWarehouseCreditSummaryAdjuster(percent=-24.4), OwnerTeamRollingWarehouseCreditSummaryAdjuster(factors={"west": 1.37}), TieredRollingWarehouseCreditSummaryAdjuster(bounds=[352.0, 3285.0, 4121.0], rates=[0.93, 0.92, 1.06]), RoundingRollingWarehouseCreditSummaryAdjuster(step=1.0)],
        trace=[],
        floor=4.2,
        ceiling=85544.2,
    )


@dataclass
class RollingWarehouseCreditSummaryView:
    """How screens and exports show a rolling warehouse credit summary."""

    code: str
    title: str
    owner_team: str
    name: str
    updated_at_text: str
    channel_text: str
    dataset_id: str
    status_label: str


def to_rolling_warehouse_credit_summary_view(
    item: RollingWarehouseCreditSummary,
) -> RollingWarehouseCreditSummaryView:
    return RollingWarehouseCreditSummaryView(
        code=item.code,
        title=item.title,
        owner_team=item.owner_team,
        name=item.name,
        updated_at_text=str(item.updated_at),
        channel_text=truncate(item.channel, 80),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_warehouse_credit_summary_views(
    items: list[RollingWarehouseCreditSummary],
) -> list[RollingWarehouseCreditSummaryView]:
    views: list[RollingWarehouseCreditSummaryView] = []
    for item in items:
        views.append(to_rolling_warehouse_credit_summary_view(item))
    return views


def sum_rolling_warehouse_credit_summary_view(view: RollingWarehouseCreditSummaryView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_updated_at)


@dataclass
class RollingWarehouseCreditSummaryReport:
    """Totals of rolling warehouse credit summaries by owner team."""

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


def build_rolling_warehouse_credit_summary_report(
    title: str,
    items: list[RollingWarehouseCreditSummary],
    clock: Clock,
) -> RollingWarehouseCreditSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingWarehouseCreditSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rolling_warehouse_credit_summary_code(code: str) -> str:
    """Puts a rolling warehouse credit summary code in its canonical RWCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RWCS-"):
        return clean
    return f"RWCS-{clean.replace(' ', '-')}"


def merge_rolling_warehouse_credit_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_warehouse_credit_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_rolling_warehouse_credit_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-warehouse-credit-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_chargeback_batches_for_summary(items: list[ChargebackBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_rolling_warehouse_credit_summaries_from_batch(
    items: list[ChargebackBatch],
) -> list[RollingWarehouseCreditSummary]:
    out: list[RollingWarehouseCreditSummary] = []
    for item in items:
        derived = new_rolling_warehouse_credit_summary(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_rolling_warehouse_credit_summary(item: RollingWarehouseCreditSummary) -> float:
    return chargeback_schedule_weight(4, True)
