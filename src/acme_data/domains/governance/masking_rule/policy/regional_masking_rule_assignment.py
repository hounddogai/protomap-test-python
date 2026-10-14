"""Regional masking rule assignments: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalMaskingRuleAssignmentStatus(StrEnum):
    """Where a regional masking rule assignment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalMaskingRuleAssignment:
    """A regional masking rule assignment as the masking rule team keeps it."""

    code: str
    title: str
    quantity: int
    country: str
    accuracy: float
    unit: str
    score: float
    sequence: int
    version: int
    segment: str
    status: RegionalMaskingRuleAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMaskingRuleAssignmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalMaskingRuleAssignmentStatus) -> bool:
        match self.status:
            case RegionalMaskingRuleAssignmentStatus.IDLE:
                return next_ == RegionalMaskingRuleAssignmentStatus.READY or next_ == RegionalMaskingRuleAssignmentStatus.STOPPED
            case RegionalMaskingRuleAssignmentStatus.WARMING:
                match next_:
                    case RegionalMaskingRuleAssignmentStatus.READY:
                        return True
                return False
            case RegionalMaskingRuleAssignmentStatus.READY:
                match next_:
                    case RegionalMaskingRuleAssignmentStatus.DRAINING:
                        return True
                return False
            case RegionalMaskingRuleAssignmentStatus.DRAINING:
                return next_ == RegionalMaskingRuleAssignmentStatus.STOPPED
        return False

    def move_to(self, next_: RegionalMaskingRuleAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional masking rule assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'regional masking rule assignment'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.sequence) + self.accuracy, 2)

    def copy(self) -> RegionalMaskingRuleAssignment:
        return RegionalMaskingRuleAssignment(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            country=self.country,
            accuracy=self.accuracy,
            unit=self.unit,
            score=self.score,
            sequence=self.sequence,
            version=self.version,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_masking_rule_assignment(code: str, title: str) -> RegionalMaskingRuleAssignment:
    """Starts a regional masking rule assignment in status idle."""
    return RegionalMaskingRuleAssignment(
        code=code,
        title=title,
        quantity=0,
        country="",
        accuracy=0.0,
        unit="",
        score=0.0,
        sequence=0,
        version=0,
        segment="",
        status=RegionalMaskingRuleAssignmentStatus.IDLE,
    )


class RegionalMaskingRuleAssignmentRule(Protocol):
    """A rule a regional masking rule assignment must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMaskingRuleAssignment) -> list[str]: ...


@dataclass
class RegionalMaskingRuleAssignmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: RegionalMaskingRuleAssignment) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMaskingRuleAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: RegionalMaskingRuleAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMaskingRuleAssignmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RegionalMaskingRuleAssignment) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalMaskingRuleAssignmentUnitLengthRule:
    max_length: int

    def check(self, item: RegionalMaskingRuleAssignment) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMaskingRuleAssignmentValidator:
    """Runs every rule of a regional masking rule assignment."""

    rules: list[RegionalMaskingRuleAssignmentRule]

    def validate(self, item: RegionalMaskingRuleAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalMaskingRuleAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMaskingRuleAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_masking_rule_assignment_validator() -> RegionalMaskingRuleAssignmentValidator:
    return RegionalMaskingRuleAssignmentValidator(
        rules=[RegionalMaskingRuleAssignmentScoreRangeRule(min=2.5, max=3297.1), RegionalMaskingRuleAssignmentCodeLengthRule(max_length=255), RegionalMaskingRuleAssignmentSequenceRangeRule(min=32, max=32), RegionalMaskingRuleAssignmentUnitLengthRule(max_length=1000)],
    )


class RegionalMaskingRuleAssignmentStore(Protocol):
    """Keeps regional masking rule assignments by code."""

    def find(self, code: str) -> RegionalMaskingRuleAssignment | None: ...

    def save(self, item: RegionalMaskingRuleAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMaskingRuleAssignment]: ...


@dataclass
class MemoryRegionalMaskingRuleAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMaskingRuleAssignment]
    order: list[str]

    def find(self, code: str) -> RegionalMaskingRuleAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMaskingRuleAssignment) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[RegionalMaskingRuleAssignment]:
        out: list[RegionalMaskingRuleAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_masking_rule_assignment_store() -> RegionalMaskingRuleAssignmentStore:
    return MemoryRegionalMaskingRuleAssignmentStore(items={}, order=[])


@dataclass
class CachedRegionalMaskingRuleAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMaskingRuleAssignmentStore
    entries: dict[str, RegionalMaskingRuleAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMaskingRuleAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMaskingRuleAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMaskingRuleAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMaskingRuleAssignment]:
        return self.inner.list()


def new_cached_regional_masking_rule_assignment_store(
    inner: MemoryRegionalMaskingRuleAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RegionalMaskingRuleAssignmentStore:
    return CachedRegionalMaskingRuleAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMaskingRuleAssignmentQuery:
    """Selects regional masking rule assignments. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMaskingRuleAssignment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMaskingRuleAssignment]) -> list[RegionalMaskingRuleAssignment]:
        matched: list[RegionalMaskingRuleAssignment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_masking_rule_assignments(
    store: RegionalMaskingRuleAssignmentStore,
    query: RegionalMaskingRuleAssignmentQuery,
) -> list[RegionalMaskingRuleAssignment]:
    return query.apply(store.list())


class RegionalMaskingRuleAssignmentModifier(Protocol):
    """One step of the regional masking rule assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMaskingRuleAssignment, value: float) -> float: ...


@dataclass
class CapRegionalMaskingRuleAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalMaskingRuleAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CountryRegionalMaskingRuleAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RegionalMaskingRuleAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRegionalMaskingRuleAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMaskingRuleAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalMaskingRuleAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalMaskingRuleAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalMaskingRuleAssignmentQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: RegionalMaskingRuleAssignment, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RegionalMaskingRuleAssignmentEngine:
    """Runs the regional masking rule assignment steps in order and keeps a trace of each."""

    steps: list[RegionalMaskingRuleAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalMaskingRuleAssignment) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[RegionalMaskingRuleAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_masking_rule_assignment_engine(flags: Registry) -> RegionalMaskingRuleAssignmentEngine:
    return RegionalMaskingRuleAssignmentEngine(
        steps=[CapRegionalMaskingRuleAssignmentAdjuster(cap=15267.0), CountryRegionalMaskingRuleAssignmentAdjuster(factors={"online": 1.06, "east": 1.32}), RoundingRegionalMaskingRuleAssignmentAdjuster(step=0.05), FlaggedRegionalMaskingRuleAssignmentAdjuster(flags=flags, flag="regional-masking-rule-assignment-seasonal", percent=-5.2), RegionalMaskingRuleAssignmentQuantityOffsetAdjuster(weight=1.92)],
        trace=[],
        floor=3.8,
        ceiling=59422.3,
    )


@dataclass
class RegionalMaskingRuleAssignmentReport:
    """Totals of regional masking rule assignments by country."""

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


def build_regional_masking_rule_assignment_report(
    title: str,
    items: list[RegionalMaskingRuleAssignment],
    clock: Clock,
) -> RegionalMaskingRuleAssignmentReport:
    groups: dict[str, list[RegionalMaskingRuleAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalMaskingRuleAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return RegionalMaskingRuleAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalMaskingRuleAssignmentDesk:
    """Moves regional masking rule assignments through their life cycle and keeps a journal of what it did."""

    store: RegionalMaskingRuleAssignmentStore
    validator: RegionalMaskingRuleAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: RegionalMaskingRuleAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional masking rule assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalMaskingRuleAssignmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional masking rule assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalMaskingRuleAssignmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional masking rule assignment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_masking_rule_assignment_desk(
    store: RegionalMaskingRuleAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> RegionalMaskingRuleAssignmentDesk:
    return RegionalMaskingRuleAssignmentDesk(
        store=store,
        validator=default_regional_masking_rule_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_masking_rule_assignment_engine(flags),
    )


def probe_regional_masking_rule_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-masking-rule-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_masking_rule_assignment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
