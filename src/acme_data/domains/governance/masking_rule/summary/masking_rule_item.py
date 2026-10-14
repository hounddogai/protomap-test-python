"""Masking rule items: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class MaskingRuleItemStatus(StrEnum):
    """Where a masking rule item is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MaskingRuleItem:
    """A masking rule item. Its code is unique within a tenant."""

    code: str
    name: str
    score: float
    ratio: float
    starts_at: int
    channel: str
    weight: float
    dataset_id: str
    limit: int
    amount: float
    status: MaskingRuleItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleItemStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleItemStatus) -> bool:
        match self.status:
            case MaskingRuleItemStatus.REQUESTED:
                match next_:
                    case MaskingRuleItemStatus.EXPIRED:
                        return True
                return False
            case MaskingRuleItemStatus.GRANTED:
                match next_:
                    case MaskingRuleItemStatus.REVOKED | MaskingRuleItemStatus.EXPIRED:
                        return True
                return False
            case MaskingRuleItemStatus.REVOKED:
                match next_:
                    case MaskingRuleItemStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_volume(self) -> float:
        return round(float(self.limit) + float(self.starts_at), 2)

    def copy(self) -> MaskingRuleItem:
        return MaskingRuleItem(
            code=self.code,
            name=self.name,
            score=self.score,
            ratio=self.ratio,
            starts_at=self.starts_at,
            channel=self.channel,
            weight=self.weight,
            dataset_id=self.dataset_id,
            limit=self.limit,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_masking_rule_item(code: str, name: str) -> MaskingRuleItem:
    """Starts a masking rule item in status requested."""
    return MaskingRuleItem(
        code=code,
        name=name,
        score=0.0,
        ratio=0.0,
        starts_at=0,
        channel="",
        weight=0.0,
        dataset_id="",
        limit=0,
        amount=0.0,
        status=MaskingRuleItemStatus.REQUESTED,
    )


class MaskingRuleItemRule(Protocol):
    """A rule a masking rule item must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleItem) -> list[str]: ...


@dataclass
class MaskingRuleItemAllowedChannelRule:
    allowed: list[str]

    def check(self, item: MaskingRuleItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is not allowed"]
        return []


@dataclass
class MaskingRuleItemRequiredDatasetIdRule:
    message: str

    def check(self, item: MaskingRuleItem) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleItemRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleItemWeightRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleItem) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleItemNameLengthRule:
    max_length: int

    def check(self, item: MaskingRuleItem) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleItemValidator:
    """Runs every rule of a masking rule item."""

    rules: list[MaskingRuleItemRule]

    def validate(self, item: MaskingRuleItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_item_validator() -> MaskingRuleItemValidator:
    return MaskingRuleItemValidator(
        rules=[MaskingRuleItemAllowedChannelRule(allowed=["seasonal", "adaptive", "strict"]), MaskingRuleItemRequiredDatasetIdRule(message="masking rule item needs this field"), MaskingRuleItemRequiredCodeRule(message="masking rule item needs an entry"), MaskingRuleItemWeightRangeRule(min=2.4, max=61.0), MaskingRuleItemNameLengthRule(max_length=255)],
    )


class MaskingRuleItemModifier(Protocol):
    """One step of the masking rule item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleItem, value: float) -> float: ...


@dataclass
class FlaggedMaskingRuleItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMaskingRuleItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingMaskingRuleItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MaskingRuleItemEngine:
    """Runs the masking rule item steps in order and keeps a trace of each."""

    steps: list[MaskingRuleItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MaskingRuleItem) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[MaskingRuleItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_masking_rule_item_engine(flags: Registry) -> MaskingRuleItemEngine:
    return MaskingRuleItemEngine(
        steps=[FlaggedMaskingRuleItemAdjuster(flags=flags, flag="masking-rule-item-tiered", percent=0.0), MinimumMaskingRuleItemAdjuster(minimum=43.5), RoundingMaskingRuleItemAdjuster(step=0.1)],
        trace=[],
        floor=3.0,
        ceiling=15688.7,
    )


@dataclass
class MaskingRuleItemView:
    """How screens and exports show a masking rule item."""

    code: str
    name: str
    score: str
    ratio: str
    starts_at: str
    channel: str
    weight_text: str
    dataset_id_text: str
    limit_text: str
    amount_text: str
    status_label: str


def to_masking_rule_item_view(item: MaskingRuleItem) -> MaskingRuleItemView:
    return MaskingRuleItemView(
        code=truncate(item.code, 64),
        name=item.name,
        score=format(item.score, ".2f"),
        ratio=format(item.ratio, ".2f"),
        starts_at=str(item.starts_at),
        channel=truncate(item.channel, 64),
        weight_text=format(item.weight, ".2f"),
        dataset_id_text=truncate(item.dataset_id, 64),
        limit_text=str(item.limit),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_item_views(items: list[MaskingRuleItem]) -> list[MaskingRuleItemView]:
    views: list[MaskingRuleItemView] = []
    for item in items:
        views.append(to_masking_rule_item_view(item))
    return views


def sum_masking_rule_item_view(view: MaskingRuleItemView) -> float:
    parsed_score = float(view.score)
    parsed_ratio = float(view.ratio)
    parsed_starts_at = int(view.starts_at)
    return parsed_score + parsed_ratio + float(parsed_starts_at)


def merge_masking_rule_item_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_masking_rule_item_code(code: str) -> str:
    """Puts a masking rule item code in its canonical MRI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRI-"):
        return clean
    return f"MRI-{clean.replace(' ', '-')}"


def masking_rule_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def masking_rule_item_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
