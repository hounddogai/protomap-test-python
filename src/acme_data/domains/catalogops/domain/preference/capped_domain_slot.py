"""Capped domain slots: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedDomainSlotStatus(StrEnum):
    """Where a capped domain slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedDomainSlot:
    """A capped domain slot as the domain team keeps it."""

    code: str
    title: str
    freshness_hours: int
    model_id: str
    approved: bool
    category: str
    revision: int
    status: CappedDomainSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDomainSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedDomainSlotStatus) -> bool:
        match self.status:
            case CappedDomainSlotStatus.IDLE:
                match next_:
                    case CappedDomainSlotStatus.READY:
                        return True
                return False
            case CappedDomainSlotStatus.WARMING:
                match next_:
                    case CappedDomainSlotStatus.DRAINING:
                        return True
                return False
            case CappedDomainSlotStatus.READY:
                match next_:
                    case CappedDomainSlotStatus.DRAINING | CappedDomainSlotStatus.STOPPED:
                        return True
                return False
            case CappedDomainSlotStatus.DRAINING:
                return next_ == CappedDomainSlotStatus.STOPPED
        return False

    def move_to(self, next_: CappedDomainSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped domain slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(float(self.freshness_hours) - float(self.revision), 2)

    def copy(self) -> CappedDomainSlot:
        return CappedDomainSlot(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            model_id=self.model_id,
            approved=self.approved,
            category=self.category,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_capped_domain_slot(code: str, title: str) -> CappedDomainSlot:
    """Starts a capped domain slot in status idle."""
    return CappedDomainSlot(
        code=code,
        title=title,
        freshness_hours=0,
        model_id="",
        approved=False,
        category="",
        revision=0,
        status=CappedDomainSlotStatus.IDLE,
    )


class CappedDomainSlotRule(Protocol):
    """A rule a capped domain slot must pass. Check returns its problems, or none."""

    def check(self, item: CappedDomainSlot) -> list[str]: ...


@dataclass
class CappedDomainSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedDomainSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class CappedDomainSlotRequiredCategoryRule:
    message: str

    def check(self, item: CappedDomainSlot) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDomainSlotRequiredCodeRule:
    message: str

    def check(self, item: CappedDomainSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDomainSlotModelIdLengthRule:
    max_length: int

    def check(self, item: CappedDomainSlot) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDomainSlotTitleLengthRule:
    max_length: int

    def check(self, item: CappedDomainSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedDomainSlotValidator:
    """Runs every rule of a capped domain slot."""

    rules: list[CappedDomainSlotRule]

    def validate(self, item: CappedDomainSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedDomainSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDomainSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_domain_slot_validator() -> CappedDomainSlotValidator:
    return CappedDomainSlotValidator(
        rules=[CappedDomainSlotAllowedCodeRule(allowed=[]), CappedDomainSlotRequiredCategoryRule(message="capped domain slot needs an entry"), CappedDomainSlotRequiredCodeRule(message="capped domain slot needs a value"), CappedDomainSlotModelIdLengthRule(max_length=64), CappedDomainSlotTitleLengthRule(max_length=86400)],
    )


class CappedDomainSlotModifier(Protocol):
    """One step of the capped domain slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedDomainSlot, value: float) -> float: ...


@dataclass
class PercentCappedDomainSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedDomainSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryCappedDomainSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: CappedDomainSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedDomainSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedDomainSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedDomainSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedDomainSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedDomainSlotEngine:
    """Runs the capped domain slot steps in order and keeps a trace of each."""

    steps: list[CappedDomainSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedDomainSlot) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedDomainSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_domain_slot_engine() -> CappedDomainSlotEngine:
    return CappedDomainSlotEngine(
        steps=[PercentCappedDomainSlotAdjuster(percent=-15.1), CategoryCappedDomainSlotAdjuster(factors={"north": 1.27}), TieredCappedDomainSlotAdjuster(bounds=[1161.0, 1171.0, 5723.0], rates=[0.97, 1.19, 1.05]), MinimumCappedDomainSlotAdjuster(minimum=38.8)],
        trace=[],
        floor=1.6,
        ceiling=23139.4,
    )


@dataclass
class CappedDomainSlotView:
    """How screens and exports show a capped domain slot."""

    code: str
    title: str
    freshness_hours: str
    model_id_text: str
    approved: str
    category: str
    revision_text: str
    status_label: str


def to_capped_domain_slot_view(item: CappedDomainSlot) -> CappedDomainSlotView:
    return CappedDomainSlotView(
        code=item.code,
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        model_id_text=item.model_id,
        approved=f"{item.approved}",
        category=item.category,
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_capped_domain_slot_views(items: list[CappedDomainSlot]) -> list[CappedDomainSlotView]:
    views: list[CappedDomainSlotView] = []
    for item in items:
        views.append(to_capped_domain_slot_view(item))
    return views


def sum_capped_domain_slot_view(view: CappedDomainSlotView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_revision = int(view.revision_text)
    return float(parsed_freshness_hours) + float(parsed_revision)


@dataclass
class CappedDomainSlotReport:
    """Totals of capped domain slots by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_capped_domain_slot_report(
    title: str,
    items: list[CappedDomainSlot],
    clock: Clock,
) -> CappedDomainSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return CappedDomainSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_capped_domain_slot_code(code: str) -> str:
    """Puts a capped domain slot code in its canonical CDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CDS-"):
        return clean
    return f"CDS-{clean.replace(' ', '-')}"


def probe_capped_domain_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-domain-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_domain_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
