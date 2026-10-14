"""Glossary term scores: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.steward_snapshot.adaptive_steward_snapshot import (
    adaptive_steward_snapshot_weight,
)
from acme_data.domains.catalogops.steward.steward_snapshot.steward_forecast import StewardForecast
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlossaryTermScoreStatus(StrEnum):
    """Where a glossary term score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlossaryTermScore:
    """One glossary term score, with what the planners need to act on it."""

    code: str
    title: str
    retries: int
    owner_id: str
    partition: str
    status: GlossaryTermScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermScoreStatus) -> bool:
        match self.status:
            case GlossaryTermScoreStatus.DRAFT:
                match next_:
                    case GlossaryTermScoreStatus.ACTIVE | GlossaryTermScoreStatus.CLOSED:
                        return True
                return False
            case GlossaryTermScoreStatus.PENDING:
                match next_:
                    case GlossaryTermScoreStatus.CLOSED:
                        return True
                return False
            case GlossaryTermScoreStatus.ACTIVE:
                match next_:
                    case GlossaryTermScoreStatus.CLOSED:
                        return True
                return False
            case GlossaryTermScoreStatus.SUSPENDED:
                match next_:
                    case GlossaryTermScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> GlossaryTermScore:
        return GlossaryTermScore(
            code=self.code,
            title=self.title,
            retries=self.retries,
            owner_id=self.owner_id,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_glossary_term_score(code: str, title: str) -> GlossaryTermScore:
    """Starts a glossary term score in status draft."""
    return GlossaryTermScore(
        code=code,
        title=title,
        retries=0,
        owner_id="",
        partition="",
        status=GlossaryTermScoreStatus.DRAFT,
    )


class GlossaryTermScoreAdjuster(Protocol):
    """One step of the glossary term score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermScore, value: float) -> float: ...


@dataclass
class PercentGlossaryTermScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlossaryTermScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlossaryTermScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlossaryTermScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlossaryTermScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleGlossaryTermScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlossaryTermScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlossaryTermScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlossaryTermScoreRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: GlossaryTermScore, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class GlossaryTermScoreEngine:
    """Runs the glossary term score steps in order and keeps a trace of each."""

    steps: list[GlossaryTermScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlossaryTermScore) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[GlossaryTermScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_glossary_term_score_engine(flags: Registry) -> GlossaryTermScoreEngine:
    return GlossaryTermScoreEngine(
        steps=[PercentGlossaryTermScoreAdjuster(percent=-20.3), MinimumGlossaryTermScoreAdjuster(minimum=47.5), FlaggedGlossaryTermScoreAdjuster(flags=flags, flag="glossary-term-score-primary", percent=2.6), TitleGlossaryTermScoreAdjuster(factors={"west": 1.25, "retail": 0.94, "south": 0.78}), TieredGlossaryTermScoreAdjuster(bounds=[3162.0, 7363.0, 8235.0], rates=[0.8, 0.82, 1.06]), GlossaryTermScoreRetriesOffsetAdjuster(weight=1.47)],
        trace=[],
        floor=3.0,
        ceiling=13534.8,
    )


def glossary_term_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.52
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_glossary_term_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("glossary-term-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def glossary_term_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36314.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36314.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_glossary_term_score_code(code: str) -> str:
    """Puts a glossary term score code in its canonical GTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTS-"):
        return clean
    return f"GTS-{clean.replace(' ', '-')}"


def summarize_steward_forecasts_for_score(items: list[StewardForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_glossary_term_scores_from_forecast(items: list[StewardForecast]) -> list[GlossaryTermScore]:
    out: list[GlossaryTermScore] = []
    for item in items:
        derived = new_glossary_term_score(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_glossary_term_score(item: GlossaryTermScore) -> float:
    return adaptive_steward_snapshot_weight(5, True)
