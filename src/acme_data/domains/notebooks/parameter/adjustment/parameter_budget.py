"""Parameter budgets: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.plan.cell_run_draft import CellRunDraft
from acme_data.domains.notebooks.cell_run.plan.cell_run_plan import cell_run_plan_weight
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class ParameterBudgetStatus(StrEnum):
    """Where a parameter budget is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ParameterBudget:
    """A parameter budget. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    schema_version: int
    tags: list[str]
    model_id: str
    row_count: int
    ratio: float
    capacity: int
    status: ParameterBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterBudgetStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ParameterBudgetStatus) -> bool:
        match self.status:
            case ParameterBudgetStatus.REQUESTED:
                match next_:
                    case ParameterBudgetStatus.GRANTED:
                        return True
                return False
            case ParameterBudgetStatus.GRANTED:
                return next_ == ParameterBudgetStatus.REVOKED or next_ == ParameterBudgetStatus.EXPIRED
            case ParameterBudgetStatus.REVOKED:
                return next_ == ParameterBudgetStatus.EXPIRED
        return False

    def move_to(self, next_: ParameterBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'parameter budget'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.row_count) - float(self.capacity), 2)

    def copy(self) -> ParameterBudget:
        return ParameterBudget(
            code=self.code,
            title=self.title,
            currency=self.currency,
            schema_version=self.schema_version,
            tags=self.tags,
            model_id=self.model_id,
            row_count=self.row_count,
            ratio=self.ratio,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_parameter_budget(code: str, title: str) -> ParameterBudget:
    """Starts a parameter budget in status requested."""
    return ParameterBudget(
        code=code,
        title=title,
        currency="",
        schema_version=0,
        tags=[],
        model_id="",
        row_count=0,
        ratio=0.0,
        capacity=0,
        status=ParameterBudgetStatus.REQUESTED,
    )


class ParameterBudgetRule(Protocol):
    """A rule a parameter budget must pass. Check returns its problems, or none."""

    def check(self, item: ParameterBudget) -> list[str]: ...


@dataclass
class ParameterBudgetSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ParameterBudget) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ParameterBudgetTitleLengthRule:
    max_length: int

    def check(self, item: ParameterBudget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterBudgetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ParameterBudget) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ParameterBudgetRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ParameterBudget) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterBudgetRatioRangeRule:
    min: float
    max: float

    def check(self, item: ParameterBudget) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterBudgetTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ParameterBudget) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ParameterBudgetValidator:
    """Runs every rule of a parameter budget."""

    rules: list[ParameterBudgetRule]

    def validate(self, item: ParameterBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_budget_validator() -> ParameterBudgetValidator:
    return ParameterBudgetValidator(
        rules=[ParameterBudgetSchemaVersionRangeRule(min=64, max=64), ParameterBudgetTitleLengthRule(max_length=64), ParameterBudgetCapacityRangeRule(min=255, max=3600), ParameterBudgetRowCountRangeRule(min=16, max=255), ParameterBudgetRatioRangeRule(min=1.0, max=889.4), ParameterBudgetTagsLimitRule(max_count=80, banned=["seasonal", "pending", "capped"])],
    )


@dataclass
class ParameterBudgetView:
    """How screens and exports show a parameter budget."""

    code: str
    title: str
    currency: str
    schema_version: str
    model_id_text: str
    row_count: str
    ratio: str
    capacity: str
    status_label: str


def to_parameter_budget_view(item: ParameterBudget) -> ParameterBudgetView:
    return ParameterBudgetView(
        code=truncate(item.code, 40),
        title=item.title,
        currency=item.currency,
        schema_version=str(item.schema_version),
        model_id_text=item.model_id,
        row_count=str(item.row_count),
        ratio=format(item.ratio, ".2f"),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_budget_views(items: list[ParameterBudget]) -> list[ParameterBudgetView]:
    views: list[ParameterBudgetView] = []
    for item in items:
        views.append(to_parameter_budget_view(item))
    return views


def sum_parameter_budget_view(view: ParameterBudgetView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_row_count = int(view.row_count)
    parsed_ratio = float(view.ratio)
    return float(parsed_schema_version) + float(parsed_row_count) + parsed_ratio


def merge_parameter_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_parameter_budget_code(code: str) -> str:
    """Puts a parameter budget code in its canonical PB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PB-"):
        return clean
    return f"PB-{clean.replace(' ', '-')}"


def parameter_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_cell_run_drafts_for_budget(items: list[CellRunDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_parameter_budgets_from_draft(items: list[CellRunDraft]) -> list[ParameterBudget]:
    out: list[ParameterBudget] = []
    for item in items:
        derived = new_parameter_budget(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_parameter_budget(item: ParameterBudget) -> float:
    return cell_run_plan_weight(6, True)
