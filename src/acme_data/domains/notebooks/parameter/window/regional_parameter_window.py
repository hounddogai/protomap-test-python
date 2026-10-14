"""Regional parameter windows: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.slot.adaptive_notebook_metric import AdaptiveNotebookMetric
from acme_data.domains.notebooks.notebook.slot.notebook_mapping import notebook_mapping_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalParameterWindowStatus(StrEnum):
    """Where a regional parameter window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalParameterWindow:
    """One regional parameter window, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    watermark: int
    model_id: str
    limit: int
    locale: str
    notes: str
    status: RegionalParameterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalParameterWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalParameterWindowStatus) -> bool:
        match self.status:
            case RegionalParameterWindowStatus.CREATED:
                return next_ == RegionalParameterWindowStatus.VALIDATED
            case RegionalParameterWindowStatus.VALIDATED:
                match next_:
                    case RegionalParameterWindowStatus.PUBLISHED | RegionalParameterWindowStatus.RETIRED:
                        return True
                return False
            case RegionalParameterWindowStatus.PUBLISHED:
                return next_ == RegionalParameterWindowStatus.RETIRED
        return False

    def move_to(self, next_: RegionalParameterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional parameter window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.limit) + float(self.watermark), 2)

    def copy(self) -> RegionalParameterWindow:
        return RegionalParameterWindow(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            watermark=self.watermark,
            model_id=self.model_id,
            limit=self.limit,
            locale=self.locale,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_parameter_window(code: str, title: str) -> RegionalParameterWindow:
    """Starts a regional parameter window in status created."""
    return RegionalParameterWindow(
        code=code,
        title=title,
        dataset_id="",
        watermark=0,
        model_id="",
        limit=0,
        locale="",
        notes="",
        status=RegionalParameterWindowStatus.CREATED,
    )


class RegionalParameterWindowRule(Protocol):
    """A rule a regional parameter window must pass. Check returns its problems, or none."""

    def check(self, item: RegionalParameterWindow) -> list[str]: ...


@dataclass
class RegionalParameterWindowCodePrefixRule:
    prefix: str

    def check(self, item: RegionalParameterWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalParameterWindowDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalParameterWindow) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalParameterWindowRequiredModelIdRule:
    message: str

    def check(self, item: RegionalParameterWindow) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterWindowAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: RegionalParameterWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is duplicated"]
        return []


@dataclass
class RegionalParameterWindowValidator:
    """Runs every rule of a regional parameter window."""

    rules: list[RegionalParameterWindowRule]

    def validate(self, item: RegionalParameterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalParameterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalParameterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_parameter_window_validator() -> RegionalParameterWindowValidator:
    return RegionalParameterWindowValidator(
        rules=[RegionalParameterWindowCodePrefixRule(prefix="X"), RegionalParameterWindowDatasetIdLengthRule(max_length=3600), RegionalParameterWindowRequiredModelIdRule(message="regional parameter window needs an entry"), RegionalParameterWindowAllowedDatasetIdRule(allowed=[])],
    )


class RegionalParameterWindowStep(Protocol):
    """One step of the regional parameter window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalParameterWindow, value: float) -> float: ...


@dataclass
class FlaggedRegionalParameterWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalParameterWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalParameterWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalParameterWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalParameterWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalParameterWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalParameterWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalParameterWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalParameterWindowEngine:
    """Runs the regional parameter window steps in order and keeps a trace of each."""

    steps: list[RegionalParameterWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalParameterWindow) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[RegionalParameterWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_parameter_window_engine(flags: Registry) -> RegionalParameterWindowEngine:
    return RegionalParameterWindowEngine(
        steps=[FlaggedRegionalParameterWindowAdjuster(flags=flags, flag="regional-parameter-window-strict", percent=7.6), TieredRegionalParameterWindowAdjuster(bounds=[236.0, 1250.0, 4592.0, 8937.0], rates=[1.06, 0.87, 1.17, 1.17]), RoundingRegionalParameterWindowAdjuster(step=0.05), PercentRegionalParameterWindowAdjuster(percent=-23.1)],
        trace=[],
        floor=1.3,
        ceiling=22624.8,
    )


@dataclass
class RegionalParameterWindowView:
    """How screens and exports show a regional parameter window."""

    code_text: str
    title_text: str
    dataset_id: str
    watermark_text: str
    model_id: str
    limit: str
    locale: str
    notes: str
    status_label: str


def to_regional_parameter_window_view(item: RegionalParameterWindow) -> RegionalParameterWindowView:
    return RegionalParameterWindowView(
        code_text=item.code,
        title_text=item.title,
        dataset_id=truncate(item.dataset_id, 64),
        watermark_text=str(item.watermark),
        model_id=item.model_id,
        limit=str(item.limit),
        locale=item.locale,
        notes=truncate(item.notes, 40),
        status_label=f"{item.status}".upper(),
    )


def to_regional_parameter_window_views(items: list[RegionalParameterWindow]) -> list[RegionalParameterWindowView]:
    views: list[RegionalParameterWindowView] = []
    for item in items:
        views.append(to_regional_parameter_window_view(item))
    return views


def sum_regional_parameter_window_view(view: RegionalParameterWindowView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_limit = int(view.limit)
    return float(parsed_watermark) + float(parsed_limit)


@dataclass
class RegionalParameterWindowReport:
    """Totals of regional parameter windows by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_regional_parameter_window_report(
    title: str,
    items: list[RegionalParameterWindow],
    clock: Clock,
) -> RegionalParameterWindowReport:
    groups: dict[str, list[RegionalParameterWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalParameterWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return RegionalParameterWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_regional_parameter_window_code(code: str) -> str:
    """Puts a regional parameter window code in its canonical RPW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPW-"):
        return clean
    return f"RPW-{clean.replace(' ', '-')}"


def regional_parameter_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_regional_parameter_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-parameter-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_parameter_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9066.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9066.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_adaptive_notebook_metrics_for_window(items: list[AdaptiveNotebookMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_regional_parameter_windows_from_metric(
    items: list[AdaptiveNotebookMetric],
) -> list[RegionalParameterWindow]:
    out: list[RegionalParameterWindow] = []
    for item in items:
        derived = new_regional_parameter_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_regional_parameter_window(item: RegionalParameterWindow) -> str:
    return notebook_mapping_bucket(item.adjusted_total())
