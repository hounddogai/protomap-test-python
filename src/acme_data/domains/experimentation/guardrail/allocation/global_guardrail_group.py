"""Global guardrail groups: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlobalGuardrailGroupStatus(StrEnum):
    """Where a global guardrail group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalGuardrailGroup:
    """A global guardrail group as the guardrail team keeps it."""

    code: str
    name: str
    summary: str
    budget: float
    country: str
    amount: float
    locale: str
    margin: float
    status: GlobalGuardrailGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGuardrailGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalGuardrailGroupStatus) -> bool:
        match self.status:
            case GlobalGuardrailGroupStatus.NEW:
                match next_:
                    case GlobalGuardrailGroupStatus.RUNNING | GlobalGuardrailGroupStatus.FAILED:
                        return True
                return False
            case GlobalGuardrailGroupStatus.QUEUED:
                return next_ == GlobalGuardrailGroupStatus.RUNNING or next_ == GlobalGuardrailGroupStatus.FAILED
            case GlobalGuardrailGroupStatus.RUNNING:
                match next_:
                    case GlobalGuardrailGroupStatus.DONE | GlobalGuardrailGroupStatus.FAILED:
                        return True
                return False
            case GlobalGuardrailGroupStatus.DONE:
                match next_:
                    case GlobalGuardrailGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalGuardrailGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global guardrail group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(self.budget * self.amount, 2)

    def copy(self) -> GlobalGuardrailGroup:
        return GlobalGuardrailGroup(
            code=self.code,
            name=self.name,
            summary=self.summary,
            budget=self.budget,
            country=self.country,
            amount=self.amount,
            locale=self.locale,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_guardrail_group(code: str, name: str) -> GlobalGuardrailGroup:
    """Starts a global guardrail group in status new."""
    return GlobalGuardrailGroup(
        code=code,
        name=name,
        summary="",
        budget=0.0,
        country="",
        amount=0.0,
        locale="",
        margin=0.0,
        status=GlobalGuardrailGroupStatus.NEW,
    )


class GlobalGuardrailGroupAdjuster(Protocol):
    """One step of the global guardrail group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGuardrailGroup, value: float) -> float: ...


@dataclass
class GlobalGuardrailGroupAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: GlobalGuardrailGroup, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumGlobalGuardrailGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalGuardrailGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalGuardrailGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalGuardrailGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalGuardrailGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalGuardrailGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryGlobalGuardrailGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GlobalGuardrailGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalGuardrailGroupEngine:
    """Runs the global guardrail group steps in order and keeps a trace of each."""

    steps: list[GlobalGuardrailGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalGuardrailGroup) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalGuardrailGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_guardrail_group_engine(flags: Registry) -> GlobalGuardrailGroupEngine:
    return GlobalGuardrailGroupEngine(
        steps=[GlobalGuardrailGroupAmountOffsetAdjuster(weight=0.28), MinimumGlobalGuardrailGroupAdjuster(minimum=7.0), CapGlobalGuardrailGroupAdjuster(cap=36223.0), FlaggedGlobalGuardrailGroupAdjuster(flags=flags, flag="global-guardrail-group-manual", percent=-8.0), CountryGlobalGuardrailGroupAdjuster(factors={"online": 1.08, "retail": 0.9})],
        trace=[],
        floor=4.8,
        ceiling=22751.2,
    )


@dataclass
class GlobalGuardrailGroupView:
    """How screens and exports show a global guardrail group."""

    code: str
    name: str
    summary: str
    budget_text: str
    country: str
    amount: str
    locale: str
    margin: str
    status_label: str


def to_global_guardrail_group_view(item: GlobalGuardrailGroup) -> GlobalGuardrailGroupView:
    return GlobalGuardrailGroupView(
        code=truncate(item.code, 120),
        name=item.name,
        summary=item.summary,
        budget_text=format(item.budget, ".2f"),
        country=item.country,
        amount=format(item.amount, ".2f"),
        locale=item.locale,
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_guardrail_group_views(items: list[GlobalGuardrailGroup]) -> list[GlobalGuardrailGroupView]:
    views: list[GlobalGuardrailGroupView] = []
    for item in items:
        views.append(to_global_guardrail_group_view(item))
    return views


def sum_global_guardrail_group_view(view: GlobalGuardrailGroupView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_amount = float(view.amount)
    parsed_margin = float(view.margin)
    return parsed_budget + parsed_amount + parsed_margin


def merge_global_guardrail_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_global_guardrail_group_code(code: str) -> str:
    """Puts a global guardrail group code in its canonical GGG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GGG-"):
        return clean
    return f"GGG-{clean.replace(' ', '-')}"


def global_guardrail_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
