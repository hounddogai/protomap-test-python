"""Global query cost requests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalQueryCostRequestStatus(StrEnum):
    """Where a global query cost request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalQueryCostRequest:
    """The record of a global query cost request and its current status."""

    code: str
    name: str
    active: bool
    watermark: int
    row_count: int
    capacity: int
    status: GlobalQueryCostRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryCostRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryCostRequestStatus) -> bool:
        match self.status:
            case GlobalQueryCostRequestStatus.PROPOSED:
                return next_ == GlobalQueryCostRequestStatus.APPROVED
            case GlobalQueryCostRequestStatus.APPROVED:
                match next_:
                    case GlobalQueryCostRequestStatus.REJECTED:
                        return True
                return False
            case GlobalQueryCostRequestStatus.REJECTED:
                match next_:
                    case GlobalQueryCostRequestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalQueryCostRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query cost request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(float(self.watermark) * float(self.row_count), 2)

    def copy(self) -> GlobalQueryCostRequest:
        return GlobalQueryCostRequest(
            code=self.code,
            name=self.name,
            active=self.active,
            watermark=self.watermark,
            row_count=self.row_count,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_query_cost_request(code: str, name: str) -> GlobalQueryCostRequest:
    """Starts a global query cost request in status proposed."""
    return GlobalQueryCostRequest(
        code=code,
        name=name,
        active=False,
        watermark=0,
        row_count=0,
        capacity=0,
        status=GlobalQueryCostRequestStatus.PROPOSED,
    )


class GlobalQueryCostRequestRule(Protocol):
    """A rule a global query cost request must pass. Check returns its problems, or none."""

    def check(self, item: GlobalQueryCostRequest) -> list[str]: ...


@dataclass
class GlobalQueryCostRequestActiveGuardRule:
    limit: int

    def check(self, item: GlobalQueryCostRequest) -> list[str]:
        if item.active and item.watermark > self.limit:
            return [f"watermark {item.watermark} exceeds {self.limit} while active"]
        return []


@dataclass
class GlobalQueryCostRequestCodePrefixRule:
    prefix: str

    def check(self, item: GlobalQueryCostRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalQueryCostRequestRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GlobalQueryCostRequest) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalQueryCostRequestCodeLengthRule:
    max_length: int

    def check(self, item: GlobalQueryCostRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryCostRequestNameLengthRule:
    max_length: int

    def check(self, item: GlobalQueryCostRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalQueryCostRequestWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: GlobalQueryCostRequest) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class GlobalQueryCostRequestValidator:
    """Runs every rule of a global query cost request."""

    rules: list[GlobalQueryCostRequestRule]

    def validate(self, item: GlobalQueryCostRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalQueryCostRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalQueryCostRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_query_cost_request_validator() -> GlobalQueryCostRequestValidator:
    return GlobalQueryCostRequestValidator(
        rules=[GlobalQueryCostRequestActiveGuardRule(limit=1000), GlobalQueryCostRequestCodePrefixRule(prefix="REF"), GlobalQueryCostRequestRowCountRangeRule(min=255, max=255), GlobalQueryCostRequestCodeLengthRule(max_length=86400), GlobalQueryCostRequestNameLengthRule(max_length=80), GlobalQueryCostRequestWatermarkRangeRule(min=16, max=3600)],
    )


class GlobalQueryCostRequestModifier(Protocol):
    """One step of the global query cost request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalQueryCostRequest, value: float) -> float: ...


@dataclass
class TieredGlobalQueryCostRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalQueryCostRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalQueryCostRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalQueryCostRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalQueryCostRequestWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: GlobalQueryCostRequest, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class FlaggedGlobalQueryCostRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalQueryCostRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalQueryCostRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalQueryCostRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameGlobalQueryCostRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: GlobalQueryCostRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalQueryCostRequestEngine:
    """Runs the global query cost request steps in order and keeps a trace of each."""

    steps: list[GlobalQueryCostRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalQueryCostRequest) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[GlobalQueryCostRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_query_cost_request_engine(flags: Registry) -> GlobalQueryCostRequestEngine:
    return GlobalQueryCostRequestEngine(
        steps=[TieredGlobalQueryCostRequestAdjuster(bounds=[622.0, 5811.0, 6921.0], rates=[0.89, 0.84, 1.03]), RoundingGlobalQueryCostRequestAdjuster(step=1.0), GlobalQueryCostRequestWatermarkOffsetAdjuster(weight=0.37), FlaggedGlobalQueryCostRequestAdjuster(flags=flags, flag="global-query-cost-request-primary", percent=-7.4), CapGlobalQueryCostRequestAdjuster(cap=7298.0), NameGlobalQueryCostRequestAdjuster(factors={"west": 1.15})],
        trace=[],
        floor=0.6,
        ceiling=77530.2,
    )


@dataclass
class GlobalQueryCostRequestView:
    """How screens and exports show a global query cost request."""

    code: str
    name: str
    active_text: str
    watermark: str
    row_count: str
    capacity: str
    status_label: str


def to_global_query_cost_request_view(item: GlobalQueryCostRequest) -> GlobalQueryCostRequestView:
    return GlobalQueryCostRequestView(
        code=item.code,
        name=item.name,
        active_text=f"{item.active}",
        watermark=str(item.watermark),
        row_count=str(item.row_count),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_global_query_cost_request_views(items: list[GlobalQueryCostRequest]) -> list[GlobalQueryCostRequestView]:
    views: list[GlobalQueryCostRequestView] = []
    for item in items:
        views.append(to_global_query_cost_request_view(item))
    return views


def sum_global_query_cost_request_view(view: GlobalQueryCostRequestView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_row_count = int(view.row_count)
    parsed_capacity = int(view.capacity)
    return float(parsed_watermark) + float(parsed_row_count) + float(parsed_capacity)


@dataclass
class GlobalQueryCostRequestReport:
    """Totals of global query cost requests by name."""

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


def build_global_query_cost_request_report(
    title: str,
    items: list[GlobalQueryCostRequest],
    clock: Clock,
) -> GlobalQueryCostRequestReport:
    groups: dict[str, list[GlobalQueryCostRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalQueryCostRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return GlobalQueryCostRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_query_cost_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_global_query_cost_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
