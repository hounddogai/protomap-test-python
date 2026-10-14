"""Lenient chargeback mappings: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientChargebackMappingStatus(StrEnum):
    """Where a lenient chargeback mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientChargebackMapping:
    """One lenient chargeback mapping, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    schema_version: int
    visible: bool
    window_days: int
    channel: str
    phone: str
    status: LenientChargebackMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientChargebackMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientChargebackMappingStatus) -> bool:
        match self.status:
            case LenientChargebackMappingStatus.REQUESTED:
                return next_ == LenientChargebackMappingStatus.REVOKED or next_ == LenientChargebackMappingStatus.EXPIRED
            case LenientChargebackMappingStatus.GRANTED:
                return next_ == LenientChargebackMappingStatus.REVOKED or next_ == LenientChargebackMappingStatus.EXPIRED
            case LenientChargebackMappingStatus.REVOKED:
                return next_ == LenientChargebackMappingStatus.EXPIRED
        return False

    def move_to(self, next_: LenientChargebackMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient chargeback mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(float(self.grace_days) + float(self.schema_version), 2)

    def copy(self) -> LenientChargebackMapping:
        return LenientChargebackMapping(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            schema_version=self.schema_version,
            visible=self.visible,
            window_days=self.window_days,
            channel=self.channel,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_chargeback_mapping(code: str, label: str) -> LenientChargebackMapping:
    """Starts a lenient chargeback mapping in status requested."""
    return LenientChargebackMapping(
        code=code,
        label=label,
        grace_days=0,
        schema_version=0,
        visible=False,
        window_days=0,
        channel="",
        phone="",
        status=LenientChargebackMappingStatus.REQUESTED,
    )


class LenientChargebackMappingRule(Protocol):
    """A rule a lenient chargeback mapping must pass. Check returns its problems, or none."""

    def check(self, item: LenientChargebackMapping) -> list[str]: ...


@dataclass
class LenientChargebackMappingAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LenientChargebackMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class LenientChargebackMappingRequiredChannelRule:
    message: str

    def check(self, item: LenientChargebackMapping) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientChargebackMappingLabelLengthRule:
    max_length: int

    def check(self, item: LenientChargebackMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientChargebackMappingVisibleGuardRule:
    limit: int

    def check(self, item: LenientChargebackMapping) -> list[str]:
        if item.visible and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while visible"]
        return []


@dataclass
class LenientChargebackMappingValidator:
    """Runs every rule of a lenient chargeback mapping."""

    rules: list[LenientChargebackMappingRule]

    def validate(self, item: LenientChargebackMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientChargebackMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientChargebackMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_chargeback_mapping_validator() -> LenientChargebackMappingValidator:
    return LenientChargebackMappingValidator(
        rules=[LenientChargebackMappingAllowedLabelRule(allowed=["manual", "rolling", "adaptive"]), LenientChargebackMappingRequiredChannelRule(message="lenient chargeback mapping needs this field"), LenientChargebackMappingLabelLengthRule(max_length=120), LenientChargebackMappingVisibleGuardRule(limit=80)],
    )


class LenientChargebackMappingStore(Protocol):
    """Keeps lenient chargeback mappings by code."""

    def find(self, code: str) -> LenientChargebackMapping | None: ...

    def save(self, item: LenientChargebackMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientChargebackMapping]: ...


@dataclass
class MemoryLenientChargebackMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientChargebackMapping]
    order: list[str]

    def find(self, code: str) -> LenientChargebackMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientChargebackMapping) -> None:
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

    def list(self) -> list[LenientChargebackMapping]:
        out: list[LenientChargebackMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_chargeback_mapping_store() -> LenientChargebackMappingStore:
    return MemoryLenientChargebackMappingStore(items={}, order=[])


@dataclass
class CachedLenientChargebackMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientChargebackMappingStore
    entries: dict[str, LenientChargebackMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientChargebackMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientChargebackMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientChargebackMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientChargebackMapping]:
        return self.inner.list()


def new_cached_lenient_chargeback_mapping_store(
    inner: MemoryLenientChargebackMappingStore,
    ttl: int,
    clock: Clock,
) -> LenientChargebackMappingStore:
    return CachedLenientChargebackMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientChargebackMappingQuery:
    """Selects lenient chargeback mappings. Empty fields match all."""

    channel: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientChargebackMapping) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientChargebackMapping]) -> list[LenientChargebackMapping]:
        matched: list[LenientChargebackMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_chargeback_mappings(
    store: LenientChargebackMappingStore,
    query: LenientChargebackMappingQuery,
) -> list[LenientChargebackMapping]:
    return query.apply(store.list())


class LenientChargebackMappingFactor(Protocol):
    """One step of the lenient chargeback mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientChargebackMapping, value: float) -> float: ...


@dataclass
class MinimumLenientChargebackMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientChargebackMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLenientChargebackMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientChargebackMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapLenientChargebackMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientChargebackMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLenientChargebackMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientChargebackMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelLenientChargebackMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientChargebackMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientChargebackMappingSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: LenientChargebackMapping, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class LenientChargebackMappingEngine:
    """Runs the lenient chargeback mapping steps in order and keeps a trace of each."""

    steps: list[LenientChargebackMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientChargebackMapping) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientChargebackMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_chargeback_mapping_engine(flags: Registry) -> LenientChargebackMappingEngine:
    return LenientChargebackMappingEngine(
        steps=[MinimumLenientChargebackMappingAdjuster(minimum=13.3), RoundingLenientChargebackMappingAdjuster(step=0.1), CapLenientChargebackMappingAdjuster(cap=40819.0), FlaggedLenientChargebackMappingAdjuster(flags=flags, flag="lenient-chargeback-mapping-adaptive", percent=6.5), ChannelLenientChargebackMappingAdjuster(factors={"east": 0.8, "online": 1.11, "west": 1.09}), LenientChargebackMappingSchemaVersionOffsetAdjuster(weight=0.42)],
        trace=[],
        floor=5.0,
        ceiling=92409.6,
    )


@dataclass
class LenientChargebackMappingReport:
    """Totals of lenient chargeback mappings by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_lenient_chargeback_mapping_report(
    title: str,
    items: list[LenientChargebackMapping],
    clock: Clock,
) -> LenientChargebackMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientChargebackMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientChargebackMappingManager:
    """Moves lenient chargeback mappings through their life cycle and keeps a journal of what it did."""

    store: LenientChargebackMappingStore
    validator: LenientChargebackMappingValidator
    clock: Clock
    journal: list[str]
    engine: LenientChargebackMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient chargeback mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientChargebackMappingStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient chargeback mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientChargebackMappingStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient chargeback mapping {code} not found")
        result = self.engine.price(item)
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


def new_lenient_chargeback_mapping_manager(
    store: LenientChargebackMappingStore,
    clock: Clock,
    flags: Registry,
) -> LenientChargebackMappingManager:
    return LenientChargebackMappingManager(
        store=store,
        validator=default_lenient_chargeback_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_chargeback_mapping_engine(flags),
    )


def lenient_chargeback_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def normalize_lenient_chargeback_mapping_code(code: str) -> str:
    """Puts a lenient chargeback mapping code in its canonical LCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCM-"):
        return clean
    return f"LCM-{clean.replace(' ', '-')}"
