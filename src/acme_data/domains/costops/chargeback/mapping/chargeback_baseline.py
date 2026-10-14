"""Chargeback baselines: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackBaselineStatus(StrEnum):
    """Where a chargeback baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ChargebackBaseline:
    """One chargeback baseline, with what the planners need to act on it."""

    code: str
    name: str
    expires_at: int
    ratio: float
    sample_rate: float
    drift: float
    discount: float
    contact_email: str
    status: ChargebackBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackBaselineStatus) -> bool:
        match self.status:
            case ChargebackBaselineStatus.REQUESTED:
                return next_ == ChargebackBaselineStatus.REVOKED
            case ChargebackBaselineStatus.GRANTED:
                return next_ == ChargebackBaselineStatus.REVOKED or next_ == ChargebackBaselineStatus.EXPIRED
            case ChargebackBaselineStatus.REVOKED:
                return next_ == ChargebackBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: ChargebackBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(self.discount * self.sample_rate, 2)

    def copy(self) -> ChargebackBaseline:
        return ChargebackBaseline(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            ratio=self.ratio,
            sample_rate=self.sample_rate,
            drift=self.drift,
            discount=self.discount,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_chargeback_baseline(code: str, name: str) -> ChargebackBaseline:
    """Starts a chargeback baseline in status requested."""
    return ChargebackBaseline(
        code=code,
        name=name,
        expires_at=0,
        ratio=0.0,
        sample_rate=0.0,
        drift=0.0,
        discount=0.0,
        contact_email="",
        status=ChargebackBaselineStatus.REQUESTED,
    )


class ChargebackBaselineRule(Protocol):
    """A rule a chargeback baseline must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackBaseline) -> list[str]: ...


@dataclass
class ChargebackBaselineRequiredNameRule:
    message: str

    def check(self, item: ChargebackBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackBaselineContactEmailLengthRule:
    max_length: int

    def check(self, item: ChargebackBaseline) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackBaselineRequiredContactEmailRule:
    message: str

    def check(self, item: ChargebackBaseline) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackBaselineValidator:
    """Runs every rule of a chargeback baseline."""

    rules: list[ChargebackBaselineRule]

    def validate(self, item: ChargebackBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_baseline_validator() -> ChargebackBaselineValidator:
    return ChargebackBaselineValidator(
        rules=[ChargebackBaselineRequiredNameRule(message="chargeback baseline needs this field"), ChargebackBaselineContactEmailLengthRule(max_length=255), ChargebackBaselineRequiredContactEmailRule(message="chargeback baseline needs an entry"), ChargebackBaselineCodePrefixRule(prefix="X")],
    )


class ChargebackBaselineFactor(Protocol):
    """One step of the chargeback baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackBaseline, value: float) -> float: ...


@dataclass
class NameChargebackBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ChargebackBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingChargebackBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ChargebackBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentChargebackBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredChargebackBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapChargebackBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChargebackBaselineRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ChargebackBaseline, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class ChargebackBaselineEngine:
    """Runs the chargeback baseline steps in order and keeps a trace of each."""

    steps: list[ChargebackBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackBaseline) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_baseline_engine() -> ChargebackBaselineEngine:
    return ChargebackBaselineEngine(
        steps=[NameChargebackBaselineAdjuster(factors={"central": 1.34, "retail": 1.07, "online": 0.83}), RoundingChargebackBaselineAdjuster(step=0.1), PercentChargebackBaselineAdjuster(percent=14.7), TieredChargebackBaselineAdjuster(bounds=[4546.0, 8987.0], rates=[0.85, 0.88]), CapChargebackBaselineAdjuster(cap=11937.0), ChargebackBaselineRatioOffsetAdjuster(weight=0.43)],
        trace=[],
        floor=4.7,
        ceiling=38561.1,
    )


@dataclass
class ChargebackBaselineView:
    """How screens and exports show a chargeback baseline."""

    code_text: str
    name_text: str
    expires_at_text: str
    ratio_text: str
    sample_rate: str
    drift: str
    discount: str
    contact_email: str
    status_label: str


def to_chargeback_baseline_view(item: ChargebackBaseline) -> ChargebackBaselineView:
    return ChargebackBaselineView(
        code_text=truncate(item.code, 64),
        name_text=truncate(item.name, 120),
        expires_at_text=str(item.expires_at),
        ratio_text=format(item.ratio, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        drift=format(item.drift, ".2f"),
        discount=format(item.discount, ".2f"),
        contact_email=truncate(item.contact_email, 120),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_baseline_views(items: list[ChargebackBaseline]) -> list[ChargebackBaselineView]:
    views: list[ChargebackBaselineView] = []
    for item in items:
        views.append(to_chargeback_baseline_view(item))
    return views


def sum_chargeback_baseline_view(view: ChargebackBaselineView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_ratio = float(view.ratio_text)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_expires_at) + parsed_ratio + parsed_sample_rate


@dataclass
class ChargebackBaselineReport:
    """Totals of chargeback baselines by name."""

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


def build_chargeback_baseline_report(
    title: str,
    items: list[ChargebackBaseline],
    clock: Clock,
) -> ChargebackBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ChargebackBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_chargeback_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("chargeback-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def chargeback_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
