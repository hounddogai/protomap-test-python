"""Schema budgets: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SchemaBudgetStatus(StrEnum):
    """Where a schema budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SchemaBudget:
    """A schema budget as the schema team keeps it."""

    code: str
    name: str
    minimum: float
    contact_email: str
    owner_id: str
    created_at: int
    status: SchemaBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SchemaBudgetStatus) -> bool:
        match self.status:
            case SchemaBudgetStatus.OPEN:
                match next_:
                    case SchemaBudgetStatus.ARCHIVED:
                        return True
                return False
            case SchemaBudgetStatus.IN_REVIEW:
                match next_:
                    case SchemaBudgetStatus.REOPENED:
                        return True
                return False
            case SchemaBudgetStatus.RESOLVED:
                return next_ == SchemaBudgetStatus.REOPENED
            case SchemaBudgetStatus.REOPENED:
                return next_ == SchemaBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: SchemaBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_value(self) -> float:
        return round(self.minimum - float(self.created_at), 2)

    def copy(self) -> SchemaBudget:
        return SchemaBudget(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            contact_email=self.contact_email,
            owner_id=self.owner_id,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_schema_budget(code: str, name: str) -> SchemaBudget:
    """Starts a schema budget in status open."""
    return SchemaBudget(
        code=code,
        name=name,
        minimum=0.0,
        contact_email="",
        owner_id="",
        created_at=0,
        status=SchemaBudgetStatus.OPEN,
    )


class SchemaBudgetFactor(Protocol):
    """One step of the schema budget calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaBudget, value: float) -> float: ...


@dataclass
class NameSchemaBudgetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SchemaBudget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SchemaBudgetCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: SchemaBudget, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedSchemaBudgetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaBudget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSchemaBudgetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaBudget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumSchemaBudgetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaBudget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSchemaBudgetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SchemaBudget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SchemaBudgetEngine:
    """Runs the schema budget steps in order and keeps a trace of each."""

    steps: list[SchemaBudgetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaBudget) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaBudget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_budget_engine(flags: Registry) -> SchemaBudgetEngine:
    return SchemaBudgetEngine(
        steps=[NameSchemaBudgetAdjuster(factors={"central": 1.36}), SchemaBudgetCreatedAtOffsetAdjuster(weight=1.2), FlaggedSchemaBudgetAdjuster(flags=flags, flag="schema-budget-batched", percent=-1.9), RoundingSchemaBudgetAdjuster(step=5.0), MinimumSchemaBudgetAdjuster(minimum=38.4), PercentSchemaBudgetAdjuster(percent=-13.1)],
        trace=[],
        floor=2.6,
        ceiling=21682.4,
    )


@dataclass
class SchemaBudgetView:
    """How screens and exports show a schema budget."""

    code: str
    name: str
    minimum: str
    contact_email: str
    owner_id: str
    created_at: str
    status_label: str


def to_schema_budget_view(item: SchemaBudget) -> SchemaBudgetView:
    return SchemaBudgetView(
        code=item.code,
        name=item.name,
        minimum=format(item.minimum, ".2f"),
        contact_email=item.contact_email,
        owner_id=item.owner_id,
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_schema_budget_views(items: list[SchemaBudget]) -> list[SchemaBudgetView]:
    views: list[SchemaBudgetView] = []
    for item in items:
        views.append(to_schema_budget_view(item))
    return views


def sum_schema_budget_view(view: SchemaBudgetView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_created_at = int(view.created_at)
    return parsed_minimum + float(parsed_created_at)


def probe_schema_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_schema_budget(score: float) -> str:
    """Names the band a schema budget score falls in."""
    if score < 38.6:
        return "watch"
    if score < 96.4:
        return "elevated"
    return "ok"
