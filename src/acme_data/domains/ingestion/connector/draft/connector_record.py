"""Connector records: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_entry.global_mapping_entry import classify_global_mapping_entry
from acme_data.domains.ingestion.mapping.mapping_entry.mapping_forecast import MappingForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorRecordStatus(StrEnum):
    """Where a connector record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConnectorRecord:
    """The record of a connector record and its current status."""

    code: str
    title: str
    contact_email: str
    starts_at: int
    owner_id: str
    rate: float
    updated_at: int
    cost: float
    created_at: int
    null_ratio: float
    ratio: float
    status: ConnectorRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConnectorRecordStatus) -> bool:
        match self.status:
            case ConnectorRecordStatus.NEW:
                match next_:
                    case ConnectorRecordStatus.RUNNING:
                        return True
                return False
            case ConnectorRecordStatus.QUEUED:
                match next_:
                    case ConnectorRecordStatus.DONE:
                        return True
                return False
            case ConnectorRecordStatus.RUNNING:
                match next_:
                    case ConnectorRecordStatus.DONE | ConnectorRecordStatus.FAILED:
                        return True
                return False
            case ConnectorRecordStatus.DONE:
                match next_:
                    case ConnectorRecordStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(float(self.created_at) - self.ratio, 2)

    def copy(self) -> ConnectorRecord:
        return ConnectorRecord(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            starts_at=self.starts_at,
            owner_id=self.owner_id,
            rate=self.rate,
            updated_at=self.updated_at,
            cost=self.cost,
            created_at=self.created_at,
            null_ratio=self.null_ratio,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_connector_record(code: str, title: str) -> ConnectorRecord:
    """Starts a connector record in status new."""
    return ConnectorRecord(
        code=code,
        title=title,
        contact_email="",
        starts_at=0,
        owner_id="",
        rate=0.0,
        updated_at=0,
        cost=0.0,
        created_at=0,
        null_ratio=0.0,
        ratio=0.0,
        status=ConnectorRecordStatus.NEW,
    )


class ConnectorRecordRule(Protocol):
    """A rule a connector record must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorRecord) -> list[str]: ...


@dataclass
class ConnectorRecordCostRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorRecord) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ConnectorRecordCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorRecordStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorRecord) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class ConnectorRecordTitleLengthRule:
    max_length: int

    def check(self, item: ConnectorRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorRecordUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorRecord) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorRecordValidator:
    """Runs every rule of a connector record."""

    rules: list[ConnectorRecordRule]

    def validate(self, item: ConnectorRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_record_validator() -> ConnectorRecordValidator:
    return ConnectorRecordValidator(
        rules=[ConnectorRecordCostRangeRule(min=3.1, max=4994.4), ConnectorRecordCodePrefixRule(prefix="ACM"), ConnectorRecordStartsAtRangeRule(min=86400, max=86400), ConnectorRecordTitleLengthRule(max_length=64), ConnectorRecordUpdatedAtRangeRule(min=16, max=64)],
    )


class ConnectorRecordAdjuster(Protocol):
    """One step of the connector record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorRecord, value: float) -> float: ...


@dataclass
class MinimumConnectorRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConnectorRecordUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ConnectorRecord, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class CapConnectorRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredConnectorRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentConnectorRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConnectorRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ConnectorRecordEngine:
    """Runs the connector record steps in order and keeps a trace of each."""

    steps: list[ConnectorRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConnectorRecord) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[ConnectorRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_connector_record_engine() -> ConnectorRecordEngine:
    return ConnectorRecordEngine(
        steps=[MinimumConnectorRecordAdjuster(minimum=23.3), ConnectorRecordUpdatedAtOffsetAdjuster(weight=0.21), CapConnectorRecordAdjuster(cap=47235.0), TieredConnectorRecordAdjuster(bounds=[20.0, 1009.0, 1925.0, 3715.0], rates=[1.01, 1.03, 1.06, 0.97]), PercentConnectorRecordAdjuster(percent=-13.1), RoundingConnectorRecordAdjuster(step=0.1)],
        trace=[],
        floor=4.5,
        ceiling=17614.8,
    )


@dataclass
class ConnectorRecordView:
    """How screens and exports show a connector record."""

    code_text: str
    title: str
    contact_email_text: str
    starts_at: str
    owner_id_text: str
    rate: str
    updated_at_text: str
    cost_text: str
    created_at: str
    null_ratio: str
    ratio: str
    status_label: str


def to_connector_record_view(item: ConnectorRecord) -> ConnectorRecordView:
    return ConnectorRecordView(
        code_text=item.code,
        title=item.title,
        contact_email_text=truncate(item.contact_email, 40),
        starts_at=str(item.starts_at),
        owner_id_text=item.owner_id,
        rate=format(item.rate, ".2f"),
        updated_at_text=str(item.updated_at),
        cost_text=format(item.cost, ".2f"),
        created_at=str(item.created_at),
        null_ratio=format(item.null_ratio, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_connector_record_views(items: list[ConnectorRecord]) -> list[ConnectorRecordView]:
    views: list[ConnectorRecordView] = []
    for item in items:
        views.append(to_connector_record_view(item))
    return views


def sum_connector_record_view(view: ConnectorRecordView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_rate = float(view.rate)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_starts_at) + parsed_rate + float(parsed_updated_at)


@dataclass
class ConnectorRecordReport:
    """Totals of connector records by title."""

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


def build_connector_record_report(title: str, items: list[ConnectorRecord], clock: Clock) -> ConnectorRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_connector_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def connector_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_mapping_forecasts_for_record(items: list[MappingForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_connector_records_from_forecast(items: list[MappingForecast]) -> list[ConnectorRecord]:
    out: list[ConnectorRecord] = []
    for item in items:
        derived = new_connector_record(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_connector_record(item: ConnectorRecord) -> str:
    return classify_global_mapping_entry(item.projected_load())
