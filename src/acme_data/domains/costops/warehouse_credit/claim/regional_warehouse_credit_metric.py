"""Regional warehouse credit metrics: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalWarehouseCreditMetricStatus(StrEnum):
    """Where a regional warehouse credit metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalWarehouseCreditMetric:
    """A regional warehouse credit metric as the warehouse credit team keeps it."""

    code: str
    name: str
    attributes: dict[str, str]
    dataset_id: str
    attempts: int
    channel: str
    budget: float
    status: RegionalWarehouseCreditMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalWarehouseCreditMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalWarehouseCreditMetricStatus) -> bool:
        match self.status:
            case RegionalWarehouseCreditMetricStatus.CREATED:
                return next_ == RegionalWarehouseCreditMetricStatus.VALIDATED
            case RegionalWarehouseCreditMetricStatus.VALIDATED:
                match next_:
                    case RegionalWarehouseCreditMetricStatus.RETIRED:
                        return True
                return False
            case RegionalWarehouseCreditMetricStatus.PUBLISHED:
                return next_ == RegionalWarehouseCreditMetricStatus.RETIRED
        return False

    def move_to(self, next_: RegionalWarehouseCreditMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional warehouse credit metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(self.budget + float(self.attempts), 2)

    def copy(self) -> RegionalWarehouseCreditMetric:
        return RegionalWarehouseCreditMetric(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            dataset_id=self.dataset_id,
            attempts=self.attempts,
            channel=self.channel,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_warehouse_credit_metric(code: str, name: str) -> RegionalWarehouseCreditMetric:
    """Starts a regional warehouse credit metric in status created."""
    return RegionalWarehouseCreditMetric(
        code=code,
        name=name,
        attributes={},
        dataset_id="",
        attempts=0,
        channel="",
        budget=0.0,
        status=RegionalWarehouseCreditMetricStatus.CREATED,
    )


class RegionalWarehouseCreditMetricRule(Protocol):
    """A rule a regional warehouse credit metric must pass. Check returns its problems, or none."""

    def check(self, item: RegionalWarehouseCreditMetric) -> list[str]: ...


@dataclass
class RegionalWarehouseCreditMetricCodeLengthRule:
    max_length: int

    def check(self, item: RegionalWarehouseCreditMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalWarehouseCreditMetricAllowedChannelRule:
    allowed: list[str]

    def check(self, item: RegionalWarehouseCreditMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is unknown"]
        return []


@dataclass
class RegionalWarehouseCreditMetricRequiredCodeRule:
    message: str

    def check(self, item: RegionalWarehouseCreditMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalWarehouseCreditMetricRequiredDatasetIdRule:
    message: str

    def check(self, item: RegionalWarehouseCreditMetric) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalWarehouseCreditMetricAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalWarehouseCreditMetric) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RegionalWarehouseCreditMetricValidator:
    """Runs every rule of a regional warehouse credit metric."""

    rules: list[RegionalWarehouseCreditMetricRule]

    def validate(self, item: RegionalWarehouseCreditMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalWarehouseCreditMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalWarehouseCreditMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_warehouse_credit_metric_validator() -> RegionalWarehouseCreditMetricValidator:
    return RegionalWarehouseCreditMetricValidator(
        rules=[RegionalWarehouseCreditMetricCodeLengthRule(max_length=32), RegionalWarehouseCreditMetricAllowedChannelRule(allowed=["tiered", "default"]), RegionalWarehouseCreditMetricRequiredCodeRule(message="regional warehouse credit metric needs a value"), RegionalWarehouseCreditMetricRequiredDatasetIdRule(message="regional warehouse credit metric needs a value"), RegionalWarehouseCreditMetricAttemptsRangeRule(min=64, max=64)],
    )


class RegionalWarehouseCreditMetricModifier(Protocol):
    """One step of the regional warehouse credit metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalWarehouseCreditMetric, value: float) -> float: ...


@dataclass
class MinimumRegionalWarehouseCreditMetricAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalWarehouseCreditMetric, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRegionalWarehouseCreditMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalWarehouseCreditMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalWarehouseCreditMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalWarehouseCreditMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalWarehouseCreditMetricEngine:
    """Runs the regional warehouse credit metric steps in order and keeps a trace of each."""

    steps: list[RegionalWarehouseCreditMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalWarehouseCreditMetric) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[RegionalWarehouseCreditMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_warehouse_credit_metric_engine(flags: Registry) -> RegionalWarehouseCreditMetricEngine:
    return RegionalWarehouseCreditMetricEngine(
        steps=[MinimumRegionalWarehouseCreditMetricAdjuster(minimum=28.8), FlaggedRegionalWarehouseCreditMetricAdjuster(flags=flags, flag="regional-warehouse-credit-metric-adaptive", percent=-9.7), TieredRegionalWarehouseCreditMetricAdjuster(bounds=[6246.0, 8892.0], rates=[0.9, 0.89])],
        trace=[],
        floor=3.8,
        ceiling=91861.0,
    )


@dataclass
class RegionalWarehouseCreditMetricView:
    """How screens and exports show a regional warehouse credit metric."""

    code_text: str
    name: str
    dataset_id: str
    attempts_text: str
    channel_text: str
    budget_text: str
    status_label: str


def to_regional_warehouse_credit_metric_view(
    item: RegionalWarehouseCreditMetric,
) -> RegionalWarehouseCreditMetricView:
    return RegionalWarehouseCreditMetricView(
        code_text=item.code,
        name=truncate(item.name, 64),
        dataset_id=item.dataset_id,
        attempts_text=str(item.attempts),
        channel_text=item.channel,
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_warehouse_credit_metric_views(
    items: list[RegionalWarehouseCreditMetric],
) -> list[RegionalWarehouseCreditMetricView]:
    views: list[RegionalWarehouseCreditMetricView] = []
    for item in items:
        views.append(to_regional_warehouse_credit_metric_view(item))
    return views


def sum_regional_warehouse_credit_metric_view(view: RegionalWarehouseCreditMetricView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_budget = float(view.budget_text)
    return float(parsed_attempts) + parsed_budget


def normalize_regional_warehouse_credit_metric_code(code: str) -> str:
    """Puts a regional warehouse credit metric code in its canonical RWCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RWCM-"):
        return clean
    return f"RWCM-{clean.replace(' ', '-')}"


def regional_warehouse_credit_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27165.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27165.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_warehouse_credit_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-warehouse-credit-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_warehouse_credit_metric(score: float) -> str:
    """Names the band a regional warehouse credit metric score falls in."""
    if score < 8.0:
        return "elevated"
    if score < 24.2:
        return "minimal"
    if score < 53.4:
        return "high"
    if score < 61.3:
        return "low"
    return "medium"
