"""Regional glossary term cycles: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalGlossaryTermCycleStatus(StrEnum):
    """Where a regional glossary term cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalGlossaryTermCycle:
    """A regional glossary term cycle. Its code is unique within a tenant."""

    code: str
    title: str
    segment: str
    tags: list[str]
    expires_at: int
    status: RegionalGlossaryTermCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGlossaryTermCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalGlossaryTermCycleStatus) -> bool:
        match self.status:
            case RegionalGlossaryTermCycleStatus.PROPOSED:
                return next_ == RegionalGlossaryTermCycleStatus.APPROVED
            case RegionalGlossaryTermCycleStatus.APPROVED:
                match next_:
                    case RegionalGlossaryTermCycleStatus.REJECTED | RegionalGlossaryTermCycleStatus.WITHDRAWN:
                        return True
                return False
            case RegionalGlossaryTermCycleStatus.REJECTED:
                match next_:
                    case RegionalGlossaryTermCycleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalGlossaryTermCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional glossary term cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'regional glossary term cycle'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> RegionalGlossaryTermCycle:
        return RegionalGlossaryTermCycle(
            code=self.code,
            title=self.title,
            segment=self.segment,
            tags=self.tags,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_glossary_term_cycle(code: str, title: str) -> RegionalGlossaryTermCycle:
    """Starts a regional glossary term cycle in status proposed."""
    return RegionalGlossaryTermCycle(
        code=code,
        title=title,
        segment="",
        tags=[],
        expires_at=0,
        status=RegionalGlossaryTermCycleStatus.PROPOSED,
    )


class RegionalGlossaryTermCycleRule(Protocol):
    """A rule a regional glossary term cycle must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGlossaryTermCycle) -> list[str]: ...


@dataclass
class RegionalGlossaryTermCycleRequiredCodeRule:
    message: str

    def check(self, item: RegionalGlossaryTermCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGlossaryTermCycleRequiredSegmentRule:
    message: str

    def check(self, item: RegionalGlossaryTermCycle) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGlossaryTermCycleTitleLengthRule:
    max_length: int

    def check(self, item: RegionalGlossaryTermCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGlossaryTermCycleTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RegionalGlossaryTermCycle) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RegionalGlossaryTermCycleValidator:
    """Runs every rule of a regional glossary term cycle."""

    rules: list[RegionalGlossaryTermCycleRule]

    def validate(self, item: RegionalGlossaryTermCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalGlossaryTermCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGlossaryTermCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_glossary_term_cycle_validator() -> RegionalGlossaryTermCycleValidator:
    return RegionalGlossaryTermCycleValidator(
        rules=[RegionalGlossaryTermCycleRequiredCodeRule(message="regional glossary term cycle needs an entry"), RegionalGlossaryTermCycleRequiredSegmentRule(message="regional glossary term cycle needs an entry"), RegionalGlossaryTermCycleTitleLengthRule(max_length=86400), RegionalGlossaryTermCycleTagsLimitRule(max_count=16, banned=["tiered", "default", "global"])],
    )


class RegionalGlossaryTermCycleFactor(Protocol):
    """One step of the regional glossary term cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGlossaryTermCycle, value: float) -> float: ...


@dataclass
class RoundingRegionalGlossaryTermCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalGlossaryTermCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SegmentRegionalGlossaryTermCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RegionalGlossaryTermCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalGlossaryTermCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalGlossaryTermCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalGlossaryTermCycleEngine:
    """Runs the regional glossary term cycle steps in order and keeps a trace of each."""

    steps: list[RegionalGlossaryTermCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalGlossaryTermCycle) -> float:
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

    def evaluate_all(self, items: list[RegionalGlossaryTermCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_glossary_term_cycle_engine() -> RegionalGlossaryTermCycleEngine:
    return RegionalGlossaryTermCycleEngine(
        steps=[RoundingRegionalGlossaryTermCycleAdjuster(step=1.0), SegmentRegionalGlossaryTermCycleAdjuster(factors={"retail": 1.23, "central": 1.17, "online": 1.28}), CapRegionalGlossaryTermCycleAdjuster(cap=31048.0)],
        trace=[],
        floor=2.6,
        ceiling=83009.6,
    )


def regional_glossary_term_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def regional_glossary_term_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34539.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34539.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_glossary_term_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-glossary-term-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_glossary_term_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
