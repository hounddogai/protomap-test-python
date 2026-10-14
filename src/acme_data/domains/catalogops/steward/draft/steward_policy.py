"""Steward policies: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StewardPolicyStatus(StrEnum):
    """Where a steward policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StewardPolicy:
    """The record of a steward policy and its current status."""

    code: str
    label: str
    ceiling: float
    external_ref: str
    version: int
    feature_name: str
    ends_at: int
    updated_at: int
    bytes_scanned: int
    row_count: int
    status: StewardPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StewardPolicyStatus) -> bool:
        match self.status:
            case StewardPolicyStatus.PLANNED:
                match next_:
                    case StewardPolicyStatus.IN_PROGRESS | StewardPolicyStatus.COMPLETED:
                        return True
                return False
            case StewardPolicyStatus.SCHEDULED:
                match next_:
                    case StewardPolicyStatus.CANCELLED:
                        return True
                return False
            case StewardPolicyStatus.IN_PROGRESS:
                match next_:
                    case StewardPolicyStatus.CANCELLED:
                        return True
                return False
            case StewardPolicyStatus.COMPLETED:
                match next_:
                    case StewardPolicyStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.version) - float(self.ends_at), 2)

    def copy(self) -> StewardPolicy:
        return StewardPolicy(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            external_ref=self.external_ref,
            version=self.version,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            updated_at=self.updated_at,
            bytes_scanned=self.bytes_scanned,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_steward_policy(code: str, label: str) -> StewardPolicy:
    """Starts a steward policy in status planned."""
    return StewardPolicy(
        code=code,
        label=label,
        ceiling=0.0,
        external_ref="",
        version=0,
        feature_name="",
        ends_at=0,
        updated_at=0,
        bytes_scanned=0,
        row_count=0,
        status=StewardPolicyStatus.PLANNED,
    )


class StewardPolicyRule(Protocol):
    """A rule a steward policy must pass. Check returns its problems, or none."""

    def check(self, item: StewardPolicy) -> list[str]: ...


@dataclass
class StewardPolicyExternalRefLengthRule:
    max_length: int

    def check(self, item: StewardPolicy) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardPolicyCodePrefixRule:
    prefix: str

    def check(self, item: StewardPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardPolicyRequiredExternalRefRule:
    message: str

    def check(self, item: StewardPolicy) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardPolicyCodeLengthRule:
    max_length: int

    def check(self, item: StewardPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardPolicyRequiredLabelRule:
    message: str

    def check(self, item: StewardPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardPolicyAllowedLabelRule:
    allowed: list[str]

    def check(self, item: StewardPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class StewardPolicyValidator:
    """Runs every rule of a steward policy."""

    rules: list[StewardPolicyRule]

    def validate(self, item: StewardPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_policy_validator() -> StewardPolicyValidator:
    return StewardPolicyValidator(
        rules=[StewardPolicyExternalRefLengthRule(max_length=16), StewardPolicyCodePrefixRule(prefix="ACM"), StewardPolicyRequiredExternalRefRule(message="steward policy needs a value"), StewardPolicyCodeLengthRule(max_length=3600), StewardPolicyRequiredLabelRule(message="steward policy needs an entry"), StewardPolicyAllowedLabelRule(allowed=[])],
    )


class StewardPolicyStep(Protocol):
    """One step of the steward policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardPolicy, value: float) -> float: ...


@dataclass
class RoundingStewardPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStewardPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StewardPolicyVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: StewardPolicy, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class TieredStewardPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStewardPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStewardPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StewardPolicyEngine:
    """Runs the steward policy steps in order and keeps a trace of each."""

    steps: list[StewardPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StewardPolicy) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StewardPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_steward_policy_engine() -> StewardPolicyEngine:
    return StewardPolicyEngine(
        steps=[RoundingStewardPolicyAdjuster(step=1.0), CapStewardPolicyAdjuster(cap=32264.0), StewardPolicyVersionOffsetAdjuster(weight=0.29), TieredStewardPolicyAdjuster(bounds=[1332.0, 2721.0, 5956.0, 7270.0], rates=[1.05, 0.91, 0.83, 1.17]), PercentStewardPolicyAdjuster(percent=22.8), MinimumStewardPolicyAdjuster(minimum=7.8)],
        trace=[],
        floor=0.6,
        ceiling=94291.9,
    )


@dataclass
class StewardPolicyView:
    """How screens and exports show a steward policy."""

    code_text: str
    label: str
    ceiling: str
    external_ref: str
    version: str
    feature_name_text: str
    ends_at_text: str
    updated_at: str
    bytes_scanned_text: str
    row_count: str
    status_label: str


def to_steward_policy_view(item: StewardPolicy) -> StewardPolicyView:
    return StewardPolicyView(
        code_text=item.code,
        label=item.label,
        ceiling=format(item.ceiling, ".2f"),
        external_ref=item.external_ref,
        version=str(item.version),
        feature_name_text=item.feature_name,
        ends_at_text=str(item.ends_at),
        updated_at=str(item.updated_at),
        bytes_scanned_text=str(item.bytes_scanned),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_steward_policy_views(items: list[StewardPolicy]) -> list[StewardPolicyView]:
    views: list[StewardPolicyView] = []
    for item in items:
        views.append(to_steward_policy_view(item))
    return views


def sum_steward_policy_view(view: StewardPolicyView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_version = int(view.version)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_ceiling + float(parsed_version) + float(parsed_ends_at)


@dataclass
class StewardPolicyReport:
    """Totals of steward policies by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_steward_policy_report(title: str, items: list[StewardPolicy], clock: Clock) -> StewardPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return StewardPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def steward_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98632.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98632.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_steward_policy_code(code: str) -> str:
    """Puts a steward policy code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"


def merge_steward_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
