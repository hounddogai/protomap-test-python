"""Lenient quarantine tiers: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientQuarantineTierStatus(StrEnum):
    """Where a lenient quarantine tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientQuarantineTier:
    """The record of a lenient quarantine tier and its current status."""

    code: str
    title: str
    column: str
    row_count: int
    amount: float
    dataset_id: str
    ratio: float
    currency: str
    sample_rate: float
    weight: float
    status: LenientQuarantineTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientQuarantineTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientQuarantineTierStatus) -> bool:
        match self.status:
            case LenientQuarantineTierStatus.PROPOSED:
                match next_:
                    case LenientQuarantineTierStatus.REJECTED:
                        return True
                return False
            case LenientQuarantineTierStatus.APPROVED:
                return next_ == LenientQuarantineTierStatus.REJECTED or next_ == LenientQuarantineTierStatus.WITHDRAWN
            case LenientQuarantineTierStatus.REJECTED:
                match next_:
                    case LenientQuarantineTierStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientQuarantineTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient quarantine tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient quarantine tier'} {self.code}"

    def net_load(self) -> float:
        return round(self.sample_rate * float(self.row_count), 2)

    def copy(self) -> LenientQuarantineTier:
        return LenientQuarantineTier(
            code=self.code,
            title=self.title,
            column=self.column,
            row_count=self.row_count,
            amount=self.amount,
            dataset_id=self.dataset_id,
            ratio=self.ratio,
            currency=self.currency,
            sample_rate=self.sample_rate,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_quarantine_tier(code: str, title: str) -> LenientQuarantineTier:
    """Starts a lenient quarantine tier in status proposed."""
    return LenientQuarantineTier(
        code=code,
        title=title,
        column="",
        row_count=0,
        amount=0.0,
        dataset_id="",
        ratio=0.0,
        currency="",
        sample_rate=0.0,
        weight=0.0,
        status=LenientQuarantineTierStatus.PROPOSED,
    )


class LenientQuarantineTierRule(Protocol):
    """A rule a lenient quarantine tier must pass. Check returns its problems, or none."""

    def check(self, item: LenientQuarantineTier) -> list[str]: ...


@dataclass
class LenientQuarantineTierAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: LenientQuarantineTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is too long"]
        return []


@dataclass
class LenientQuarantineTierColumnLengthRule:
    max_length: int

    def check(self, item: LenientQuarantineTier) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientQuarantineTierRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientQuarantineTier) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class LenientQuarantineTierCodePrefixRule:
    prefix: str

    def check(self, item: LenientQuarantineTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientQuarantineTierCodeLengthRule:
    max_length: int

    def check(self, item: LenientQuarantineTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientQuarantineTierRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LenientQuarantineTier) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientQuarantineTierValidator:
    """Runs every rule of a lenient quarantine tier."""

    rules: list[LenientQuarantineTierRule]

    def validate(self, item: LenientQuarantineTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientQuarantineTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientQuarantineTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_quarantine_tier_validator() -> LenientQuarantineTierValidator:
    return LenientQuarantineTierValidator(
        rules=[LenientQuarantineTierAllowedDatasetIdRule(allowed=[]), LenientQuarantineTierColumnLengthRule(max_length=80), LenientQuarantineTierRatioRangeRule(min=1.7, max=2819.1), LenientQuarantineTierCodePrefixRule(prefix="OPS"), LenientQuarantineTierCodeLengthRule(max_length=120), LenientQuarantineTierRowCountRangeRule(min=255, max=86400)],
    )


class LenientQuarantineTierStore(Protocol):
    """Keeps lenient quarantine tiers by code."""

    def find(self, code: str) -> LenientQuarantineTier | None: ...

    def save(self, item: LenientQuarantineTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientQuarantineTier]: ...


@dataclass
class MemoryLenientQuarantineTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientQuarantineTier]
    order: list[str]

    def find(self, code: str) -> LenientQuarantineTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientQuarantineTier) -> None:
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

    def list(self) -> list[LenientQuarantineTier]:
        out: list[LenientQuarantineTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_quarantine_tier_store() -> LenientQuarantineTierStore:
    return MemoryLenientQuarantineTierStore(items={}, order=[])


@dataclass
class CachedLenientQuarantineTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientQuarantineTierStore
    entries: dict[str, LenientQuarantineTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientQuarantineTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientQuarantineTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientQuarantineTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientQuarantineTier]:
        return self.inner.list()


def new_cached_lenient_quarantine_tier_store(
    inner: MemoryLenientQuarantineTierStore,
    ttl: int,
    clock: Clock,
) -> LenientQuarantineTierStore:
    return CachedLenientQuarantineTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientQuarantineTierQuery:
    """Selects lenient quarantine tiers. Empty fields match all."""

    title: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientQuarantineTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientQuarantineTier]) -> list[LenientQuarantineTier]:
        matched: list[LenientQuarantineTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_quarantine_tiers(
    store: LenientQuarantineTierStore,
    query: LenientQuarantineTierQuery,
) -> list[LenientQuarantineTier]:
    return query.apply(store.list())


class LenientQuarantineTierModifier(Protocol):
    """One step of the lenient quarantine tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientQuarantineTier, value: float) -> float: ...


@dataclass
class PercentLenientQuarantineTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientQuarantineTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLenientQuarantineTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientQuarantineTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientQuarantineTierSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: LenientQuarantineTier, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class RoundingLenientQuarantineTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientQuarantineTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleLenientQuarantineTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientQuarantineTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientQuarantineTierEngine:
    """Runs the lenient quarantine tier steps in order and keeps a trace of each."""

    steps: list[LenientQuarantineTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientQuarantineTier) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientQuarantineTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_quarantine_tier_engine() -> LenientQuarantineTierEngine:
    return LenientQuarantineTierEngine(
        steps=[PercentLenientQuarantineTierAdjuster(percent=-14.7), TieredLenientQuarantineTierAdjuster(bounds=[1118.0, 6029.0, 6615.0], rates=[0.94, 0.95, 0.91]), LenientQuarantineTierSampleRateOffsetAdjuster(weight=0.76), RoundingLenientQuarantineTierAdjuster(step=1.0), TitleLenientQuarantineTierAdjuster(factors={"retail": 1.0, "central": 1.32, "west": 0.8})],
        trace=[],
        floor=3.1,
        ceiling=51676.0,
    )


@dataclass
class LenientQuarantineTierReport:
    """Totals of lenient quarantine tiers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_lenient_quarantine_tier_report(
    title: str,
    items: list[LenientQuarantineTier],
    clock: Clock,
) -> LenientQuarantineTierReport:
    groups: dict[str, list[LenientQuarantineTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientQuarantineTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return LenientQuarantineTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientQuarantineTierService:
    """Moves lenient quarantine tiers through their life cycle and keeps a journal of what it did."""

    store: LenientQuarantineTierStore
    validator: LenientQuarantineTierValidator
    clock: Clock
    journal: list[str]
    engine: LenientQuarantineTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient quarantine tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientQuarantineTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient quarantine tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientQuarantineTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient quarantine tier {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_lenient_quarantine_tier_service(
    store: LenientQuarantineTierStore,
    clock: Clock,
) -> LenientQuarantineTierService:
    return LenientQuarantineTierService(
        store=store,
        validator=default_lenient_quarantine_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_quarantine_tier_engine(),
    )


def probe_lenient_quarantine_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-quarantine-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_lenient_quarantine_tier_code(code: str) -> str:
    """Puts a lenient quarantine tier code in its canonical LQT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LQT-"):
        return clean
    return f"LQT-{clean.replace(' ', '-')}"


def lenient_quarantine_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60
