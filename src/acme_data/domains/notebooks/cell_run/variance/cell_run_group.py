"""Cell run groups: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CellRunGroupStatus(StrEnum):
    """Where a cell run group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CellRunGroup:
    """One cell run group, with what the planners need to act on it."""

    code: str
    title: str
    visible: bool
    sample_rate: float
    weight: float
    feature_name: str
    score: float
    status: CellRunGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CellRunGroupStatus) -> bool:
        match self.status:
            case CellRunGroupStatus.NEW:
                return next_ == CellRunGroupStatus.QUEUED or next_ == CellRunGroupStatus.FAILED
            case CellRunGroupStatus.QUEUED:
                return next_ == CellRunGroupStatus.DONE or next_ == CellRunGroupStatus.FAILED
            case CellRunGroupStatus.RUNNING:
                match next_:
                    case CellRunGroupStatus.FAILED:
                        return True
                return False
            case CellRunGroupStatus.DONE:
                match next_:
                    case CellRunGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_total(self) -> float:
        return round(self.weight + self.score, 2)

    def copy(self) -> CellRunGroup:
        return CellRunGroup(
            code=self.code,
            title=self.title,
            visible=self.visible,
            sample_rate=self.sample_rate,
            weight=self.weight,
            feature_name=self.feature_name,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_cell_run_group(code: str, title: str) -> CellRunGroup:
    """Starts a cell run group in status new."""
    return CellRunGroup(
        code=code,
        title=title,
        visible=False,
        sample_rate=0.0,
        weight=0.0,
        feature_name="",
        score=0.0,
        status=CellRunGroupStatus.NEW,
    )


class CellRunGroupRule(Protocol):
    """A rule a cell run group must pass. Check returns its problems, or none."""

    def check(self, item: CellRunGroup) -> list[str]: ...


@dataclass
class CellRunGroupCodePrefixRule:
    prefix: str

    def check(self, item: CellRunGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunGroupTitleLengthRule:
    max_length: int

    def check(self, item: CellRunGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunGroupAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: CellRunGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is above maximum"]
        return []


@dataclass
class CellRunGroupWeightRangeRule:
    min: float
    max: float

    def check(self, item: CellRunGroup) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class CellRunGroupCodeLengthRule:
    max_length: int

    def check(self, item: CellRunGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunGroupValidator:
    """Runs every rule of a cell run group."""

    rules: list[CellRunGroupRule]

    def validate(self, item: CellRunGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_group_validator() -> CellRunGroupValidator:
    return CellRunGroupValidator(
        rules=[CellRunGroupCodePrefixRule(prefix="REF"), CellRunGroupTitleLengthRule(max_length=255), CellRunGroupAllowedFeatureNameRule(allowed=[]), CellRunGroupWeightRangeRule(min=0.6, max=2091.5), CellRunGroupCodeLengthRule(max_length=86400)],
    )


class CellRunGroupFactor(Protocol):
    """One step of the cell run group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunGroup, value: float) -> float: ...


@dataclass
class PercentCellRunGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleCellRunGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CellRunGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CellRunGroupWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: CellRunGroup, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class MinimumCellRunGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CellRunGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CellRunGroupEngine:
    """Runs the cell run group steps in order and keeps a trace of each."""

    steps: list[CellRunGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CellRunGroup) -> float:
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

    def evaluate_all(self, items: list[CellRunGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cell_run_group_engine() -> CellRunGroupEngine:
    return CellRunGroupEngine(
        steps=[PercentCellRunGroupAdjuster(percent=-24.0), TitleCellRunGroupAdjuster(factors={"retail": 0.9}), CellRunGroupWeightOffsetAdjuster(weight=0.6), MinimumCellRunGroupAdjuster(minimum=12.1)],
        trace=[],
        floor=1.5,
        ceiling=48846.5,
    )


@dataclass
class CellRunGroupView:
    """How screens and exports show a cell run group."""

    code: str
    title_text: str
    visible_text: str
    sample_rate_text: str
    weight_text: str
    feature_name: str
    score: str
    status_label: str


def to_cell_run_group_view(item: CellRunGroup) -> CellRunGroupView:
    return CellRunGroupView(
        code=item.code,
        title_text=truncate(item.title, 64),
        visible_text=f"{item.visible}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        weight_text=format(item.weight, ".2f"),
        feature_name=item.feature_name,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_group_views(items: list[CellRunGroup]) -> list[CellRunGroupView]:
    views: list[CellRunGroupView] = []
    for item in items:
        views.append(to_cell_run_group_view(item))
    return views


def sum_cell_run_group_view(view: CellRunGroupView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_weight = float(view.weight_text)
    parsed_score = float(view.score)
    return parsed_sample_rate + parsed_weight + parsed_score


def normalize_cell_run_group_code(code: str) -> str:
    """Puts a cell run group code in its canonical CRG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRG-"):
        return clean
    return f"CRG-{clean.replace(' ', '-')}"


def probe_cell_run_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def cell_run_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
