"""Lenient access request milestones: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientAccessRequestMilestoneStatus(StrEnum):
    """Where a lenient access request milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientAccessRequestMilestone:
    """A lenient access request milestone. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    name: str
    sample_rate: float
    bytes_scanned: int
    phone: str
    amount: float
    ceiling: float
    feature_name: str
    row_count: int
    status: LenientAccessRequestMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientAccessRequestMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientAccessRequestMilestoneStatus) -> bool:
        match self.status:
            case LenientAccessRequestMilestoneStatus.IDLE:
                return next_ == LenientAccessRequestMilestoneStatus.STOPPED
            case LenientAccessRequestMilestoneStatus.WARMING:
                match next_:
                    case LenientAccessRequestMilestoneStatus.READY | LenientAccessRequestMilestoneStatus.STOPPED:
                        return True
                return False
            case LenientAccessRequestMilestoneStatus.READY:
                match next_:
                    case LenientAccessRequestMilestoneStatus.DRAINING:
                        return True
                return False
            case LenientAccessRequestMilestoneStatus.DRAINING:
                match next_:
                    case LenientAccessRequestMilestoneStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientAccessRequestMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient access request milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'lenient access request milestone'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.sequence) + self.sample_rate, 2)

    def copy(self) -> LenientAccessRequestMilestone:
        return LenientAccessRequestMilestone(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            name=self.name,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            phone=self.phone,
            amount=self.amount,
            ceiling=self.ceiling,
            feature_name=self.feature_name,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_access_request_milestone(code: str, label: str) -> LenientAccessRequestMilestone:
    """Starts a lenient access request milestone in status idle."""
    return LenientAccessRequestMilestone(
        code=code,
        label=label,
        sequence=0,
        name="",
        sample_rate=0.0,
        bytes_scanned=0,
        phone="",
        amount=0.0,
        ceiling=0.0,
        feature_name="",
        row_count=0,
        status=LenientAccessRequestMilestoneStatus.IDLE,
    )


class LenientAccessRequestMilestoneRule(Protocol):
    """A rule a lenient access request milestone must pass. Check returns its problems, or none."""

    def check(self, item: LenientAccessRequestMilestone) -> list[str]: ...


@dataclass
class LenientAccessRequestMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientAccessRequestMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class LenientAccessRequestMilestonePhoneLengthRule:
    max_length: int

    def check(self, item: LenientAccessRequestMilestone) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAccessRequestMilestoneRequiredNameRule:
    message: str

    def check(self, item: LenientAccessRequestMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientAccessRequestMilestoneSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LenientAccessRequestMilestone) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientAccessRequestMilestoneNameLengthRule:
    max_length: int

    def check(self, item: LenientAccessRequestMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientAccessRequestMilestoneValidator:
    """Runs every rule of a lenient access request milestone."""

    rules: list[LenientAccessRequestMilestoneRule]

    def validate(self, item: LenientAccessRequestMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientAccessRequestMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientAccessRequestMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_access_request_milestone_validator() -> LenientAccessRequestMilestoneValidator:
    return LenientAccessRequestMilestoneValidator(
        rules=[LenientAccessRequestMilestoneAllowedCodeRule(allowed=["adaptive", "legacy", "global"]), LenientAccessRequestMilestonePhoneLengthRule(max_length=255), LenientAccessRequestMilestoneRequiredNameRule(message="lenient access request milestone needs a value"), LenientAccessRequestMilestoneSequenceRangeRule(min=80, max=86400), LenientAccessRequestMilestoneNameLengthRule(max_length=1000)],
    )


class LenientAccessRequestMilestoneStore(Protocol):
    """Keeps lenient access request milestones by code."""

    def find(self, code: str) -> LenientAccessRequestMilestone | None: ...

    def save(self, item: LenientAccessRequestMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientAccessRequestMilestone]: ...


@dataclass
class MemoryLenientAccessRequestMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientAccessRequestMilestone]
    order: list[str]

    def find(self, code: str) -> LenientAccessRequestMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientAccessRequestMilestone) -> None:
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

    def list(self) -> list[LenientAccessRequestMilestone]:
        out: list[LenientAccessRequestMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_access_request_milestone_store() -> LenientAccessRequestMilestoneStore:
    return MemoryLenientAccessRequestMilestoneStore(items={}, order=[])


@dataclass
class CachedLenientAccessRequestMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientAccessRequestMilestoneStore
    entries: dict[str, LenientAccessRequestMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientAccessRequestMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientAccessRequestMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientAccessRequestMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientAccessRequestMilestone]:
        return self.inner.list()


def new_cached_lenient_access_request_milestone_store(
    inner: MemoryLenientAccessRequestMilestoneStore,
    ttl: int,
    clock: Clock,
) -> LenientAccessRequestMilestoneStore:
    return CachedLenientAccessRequestMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientAccessRequestMilestoneQuery:
    """Selects lenient access request milestones. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientAccessRequestMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientAccessRequestMilestone]) -> list[LenientAccessRequestMilestone]:
        matched: list[LenientAccessRequestMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_access_request_milestones(
    store: LenientAccessRequestMilestoneStore,
    query: LenientAccessRequestMilestoneQuery,
) -> list[LenientAccessRequestMilestone]:
    return query.apply(store.list())


class LenientAccessRequestMilestoneAdjuster(Protocol):
    """One step of the lenient access request milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientAccessRequestMilestone, value: float) -> float: ...


@dataclass
class MinimumLenientAccessRequestMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientAccessRequestMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientAccessRequestMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientAccessRequestMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientAccessRequestMilestoneSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: LenientAccessRequestMilestone, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class RoundingLenientAccessRequestMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientAccessRequestMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLenientAccessRequestMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientAccessRequestMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLenientAccessRequestMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientAccessRequestMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientAccessRequestMilestoneEngine:
    """Runs the lenient access request milestone steps in order and keeps a trace of each."""

    steps: list[LenientAccessRequestMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientAccessRequestMilestone) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[LenientAccessRequestMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_access_request_milestone_engine(flags: Registry) -> LenientAccessRequestMilestoneEngine:
    return LenientAccessRequestMilestoneEngine(
        steps=[MinimumLenientAccessRequestMilestoneAdjuster(minimum=18.0), FlaggedLenientAccessRequestMilestoneAdjuster(flags=flags, flag="lenient-access-request-milestone-rolling", percent=-7.6), LenientAccessRequestMilestoneSampleRateOffsetAdjuster(weight=1.69), RoundingLenientAccessRequestMilestoneAdjuster(step=0.25), CapLenientAccessRequestMilestoneAdjuster(cap=26466.0), PercentLenientAccessRequestMilestoneAdjuster(percent=-8.6)],
        trace=[],
        floor=1.3,
        ceiling=60509.4,
    )


@dataclass
class LenientAccessRequestMilestoneReport:
    """Totals of lenient access request milestones by label."""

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


def build_lenient_access_request_milestone_report(
    title: str,
    items: list[LenientAccessRequestMilestone],
    clock: Clock,
) -> LenientAccessRequestMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientAccessRequestMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientAccessRequestMilestoneDesk:
    """Moves lenient access request milestones through their life cycle and keeps a journal of what it did."""

    store: LenientAccessRequestMilestoneStore
    validator: LenientAccessRequestMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: LenientAccessRequestMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient access request milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientAccessRequestMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient access request milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientAccessRequestMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient access request milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_access_request_milestone_desk(
    store: LenientAccessRequestMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> LenientAccessRequestMilestoneDesk:
    return LenientAccessRequestMilestoneDesk(
        store=store,
        validator=default_lenient_access_request_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_access_request_milestone_engine(flags),
    )


def lenient_access_request_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_lenient_access_request_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-access-request-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
