"""Lenient variant claims: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientVariantClaimStatus(StrEnum):
    """Where a lenient variant claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientVariantClaim:
    """A lenient variant claim as the variant team keeps it."""

    code: str
    title: str
    country: str
    duration_minutes: int
    checksum: str
    owner_team: str
    cost: float
    floor_value: float
    status: LenientVariantClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientVariantClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientVariantClaimStatus) -> bool:
        match self.status:
            case LenientVariantClaimStatus.PROPOSED:
                return next_ == LenientVariantClaimStatus.APPROVED or next_ == LenientVariantClaimStatus.REJECTED
            case LenientVariantClaimStatus.APPROVED:
                match next_:
                    case LenientVariantClaimStatus.WITHDRAWN:
                        return True
                return False
            case LenientVariantClaimStatus.REJECTED:
                return next_ == LenientVariantClaimStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientVariantClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient variant claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) - self.floor_value, 2)

    def copy(self) -> LenientVariantClaim:
        return LenientVariantClaim(
            code=self.code,
            title=self.title,
            country=self.country,
            duration_minutes=self.duration_minutes,
            checksum=self.checksum,
            owner_team=self.owner_team,
            cost=self.cost,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_lenient_variant_claim(code: str, title: str) -> LenientVariantClaim:
    """Starts a lenient variant claim in status proposed."""
    return LenientVariantClaim(
        code=code,
        title=title,
        country="",
        duration_minutes=0,
        checksum="",
        owner_team="",
        cost=0.0,
        floor_value=0.0,
        status=LenientVariantClaimStatus.PROPOSED,
    )


class LenientVariantClaimRule(Protocol):
    """A rule a lenient variant claim must pass. Check returns its problems, or none."""

    def check(self, item: LenientVariantClaim) -> list[str]: ...


@dataclass
class LenientVariantClaimRequiredChecksumRule:
    message: str

    def check(self, item: LenientVariantClaim) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientVariantClaimFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LenientVariantClaim) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class LenientVariantClaimCodeLengthRule:
    max_length: int

    def check(self, item: LenientVariantClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientVariantClaimChecksumLengthRule:
    max_length: int

    def check(self, item: LenientVariantClaim) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientVariantClaimRequiredTitleRule:
    message: str

    def check(self, item: LenientVariantClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientVariantClaimValidator:
    """Runs every rule of a lenient variant claim."""

    rules: list[LenientVariantClaimRule]

    def validate(self, item: LenientVariantClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientVariantClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientVariantClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_variant_claim_validator() -> LenientVariantClaimValidator:
    return LenientVariantClaimValidator(
        rules=[LenientVariantClaimRequiredChecksumRule(message="lenient variant claim needs this field"), LenientVariantClaimFloorValueRangeRule(min=1.6, max=2585.5), LenientVariantClaimCodeLengthRule(max_length=80), LenientVariantClaimChecksumLengthRule(max_length=3600), LenientVariantClaimRequiredTitleRule(message="lenient variant claim needs a value")],
    )


class LenientVariantClaimFactor(Protocol):
    """One step of the lenient variant claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientVariantClaim, value: float) -> float: ...


@dataclass
class FlaggedLenientVariantClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientVariantClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientVariantClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientVariantClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientVariantClaimFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: LenientVariantClaim, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class CountryLenientVariantClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LenientVariantClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLenientVariantClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientVariantClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientVariantClaimEngine:
    """Runs the lenient variant claim steps in order and keeps a trace of each."""

    steps: list[LenientVariantClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientVariantClaim) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientVariantClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_variant_claim_engine(flags: Registry) -> LenientVariantClaimEngine:
    return LenientVariantClaimEngine(
        steps=[FlaggedLenientVariantClaimAdjuster(flags=flags, flag="lenient-variant-claim-regional", percent=-8.8), MinimumLenientVariantClaimAdjuster(minimum=27.9), LenientVariantClaimFloorValueOffsetAdjuster(weight=1.14), CountryLenientVariantClaimAdjuster(factors={"east": 1.29, "retail": 1.21, "north": 0.72}), TieredLenientVariantClaimAdjuster(bounds=[520.0, 3160.0, 9200.0], rates=[0.85, 0.94, 0.97])],
        trace=[],
        floor=2.5,
        ceiling=75547.0,
    )


@dataclass
class LenientVariantClaimView:
    """How screens and exports show a lenient variant claim."""

    code: str
    title_text: str
    country: str
    duration_minutes: str
    checksum: str
    owner_team: str
    cost: str
    floor_value_text: str
    status_label: str


def to_lenient_variant_claim_view(item: LenientVariantClaim) -> LenientVariantClaimView:
    return LenientVariantClaimView(
        code=truncate(item.code, 80),
        title_text=item.title,
        country=truncate(item.country, 64),
        duration_minutes=str(item.duration_minutes),
        checksum=item.checksum,
        owner_team=item.owner_team,
        cost=format(item.cost, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_variant_claim_views(items: list[LenientVariantClaim]) -> list[LenientVariantClaimView]:
    views: list[LenientVariantClaimView] = []
    for item in items:
        views.append(to_lenient_variant_claim_view(item))
    return views


def sum_lenient_variant_claim_view(view: LenientVariantClaimView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_cost = float(view.cost)
    parsed_floor_value = float(view.floor_value_text)
    return float(parsed_duration_minutes) + parsed_cost + parsed_floor_value


@dataclass
class LenientVariantClaimReport:
    """Totals of lenient variant claims by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_lenient_variant_claim_report(
    title: str,
    items: list[LenientVariantClaim],
    clock: Clock,
) -> LenientVariantClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientVariantClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_lenient_variant_claim_code(code: str) -> str:
    """Puts a lenient variant claim code in its canonical LVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LVC-"):
        return clean
    return f"LVC-{clean.replace(' ', '-')}"


def classify_lenient_variant_claim(score: float) -> str:
    """Names the band a lenient variant claim score falls in."""
    if score < 3.6:
        return "watch"
    if score < 24.4:
        return "ok"
    return "elevated"


def lenient_variant_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_variant_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26506.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26506.0:
            break
        spent += amount
        accepted += 1
    return accepted
