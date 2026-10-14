"""Capped rule set items: the record, its calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedRuleSetItemStatus(StrEnum):
    """Where a capped rule set item is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedRuleSetItem:
    """A capped rule set item as the rule set team keeps it."""

    code: str
    name: str
    external_ref: str
    amount: float
    watermark: int
    status: CappedRuleSetItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRuleSetItemStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedRuleSetItemStatus) -> bool:
        match self.status:
            case CappedRuleSetItemStatus.DRAFT:
                return next_ == CappedRuleSetItemStatus.ACTIVE or next_ == CappedRuleSetItemStatus.SUSPENDED
            case CappedRuleSetItemStatus.PENDING:
                match next_:
                    case CappedRuleSetItemStatus.ACTIVE | CappedRuleSetItemStatus.CLOSED:
                        return True
                return False
            case CappedRuleSetItemStatus.ACTIVE:
                match next_:
                    case CappedRuleSetItemStatus.SUSPENDED | CappedRuleSetItemStatus.CLOSED:
                        return True
                return False
            case CappedRuleSetItemStatus.SUSPENDED:
                match next_:
                    case CappedRuleSetItemStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRuleSetItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rule set item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_total(self) -> float:
        return round(float(self.watermark) * self.amount, 2)

    def copy(self) -> CappedRuleSetItem:
        return CappedRuleSetItem(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            amount=self.amount,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_rule_set_item(code: str, name: str) -> CappedRuleSetItem:
    """Starts a capped rule set item in status draft."""
    return CappedRuleSetItem(
        code=code,
        name=name,
        external_ref="",
        amount=0.0,
        watermark=0,
        status=CappedRuleSetItemStatus.DRAFT,
    )


class CappedRuleSetItemAdjuster(Protocol):
    """One step of the capped rule set item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRuleSetItem, value: float) -> float: ...


@dataclass
class RoundingCappedRuleSetItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedRuleSetItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedRuleSetItemAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: CappedRuleSetItem, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CapCappedRuleSetItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedRuleSetItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedRuleSetItemEngine:
    """Runs the capped rule set item steps in order and keeps a trace of each."""

    steps: list[CappedRuleSetItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedRuleSetItem) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[CappedRuleSetItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_rule_set_item_engine() -> CappedRuleSetItemEngine:
    return CappedRuleSetItemEngine(
        steps=[RoundingCappedRuleSetItemAdjuster(step=0.1), CappedRuleSetItemAmountOffsetAdjuster(weight=1.08), CapCappedRuleSetItemAdjuster(cap=40346.0)],
        trace=[],
        floor=0.5,
        ceiling=79823.2,
    )


def merge_capped_rule_set_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_capped_rule_set_item_code(code: str) -> str:
    """Puts a capped rule set item code in its canonical CRSI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRSI-"):
        return clean
    return f"CRSI-{clean.replace(' ', '-')}"


def probe_capped_rule_set_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-rule-set-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_rule_set_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42350.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42350.0:
            break
        spent += amount
        accepted += 1
    return accepted
