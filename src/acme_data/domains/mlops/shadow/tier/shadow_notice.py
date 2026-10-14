"""Shadow notices: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class ShadowNoticeStatus(StrEnum):
    """Where a shadow notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ShadowNotice:
    """One shadow notice, with what the planners need to act on it."""

    code: str
    label: str
    model_id: str
    sequence: int
    retries: int
    phone: str
    status: ShadowNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowNoticeStatus) -> bool:
        match self.status:
            case ShadowNoticeStatus.REQUESTED:
                match next_:
                    case ShadowNoticeStatus.REVOKED:
                        return True
                return False
            case ShadowNoticeStatus.GRANTED:
                match next_:
                    case ShadowNoticeStatus.REVOKED | ShadowNoticeStatus.EXPIRED:
                        return True
                return False
            case ShadowNoticeStatus.REVOKED:
                return next_ == ShadowNoticeStatus.EXPIRED
        return False

    def move_to(self, next_: ShadowNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_volume(self) -> float:
        return round(float(self.sequence) - float(self.retries), 2)

    def copy(self) -> ShadowNotice:
        return ShadowNotice(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            sequence=self.sequence,
            retries=self.retries,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_notice(code: str, label: str) -> ShadowNotice:
    """Starts a shadow notice in status requested."""
    return ShadowNotice(
        code=code,
        label=label,
        model_id="",
        sequence=0,
        retries=0,
        phone="",
        status=ShadowNoticeStatus.REQUESTED,
    )


class ShadowNoticeRule(Protocol):
    """A rule a shadow notice must pass. Check returns its problems, or none."""

    def check(self, item: ShadowNotice) -> list[str]: ...


@dataclass
class ShadowNoticeLabelLengthRule:
    max_length: int

    def check(self, item: ShadowNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowNoticeRequiredLabelRule:
    message: str

    def check(self, item: ShadowNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowNoticeRequiredModelIdRule:
    message: str

    def check(self, item: ShadowNotice) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowNoticeModelIdLengthRule:
    max_length: int

    def check(self, item: ShadowNotice) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowNoticeSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ShadowNotice) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ShadowNoticeValidator:
    """Runs every rule of a shadow notice."""

    rules: list[ShadowNoticeRule]

    def validate(self, item: ShadowNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_notice_validator() -> ShadowNoticeValidator:
    return ShadowNoticeValidator(
        rules=[ShadowNoticeLabelLengthRule(max_length=86400), ShadowNoticeRequiredLabelRule(message="shadow notice needs a value"), ShadowNoticeRequiredModelIdRule(message="shadow notice needs an entry"), ShadowNoticeModelIdLengthRule(max_length=3600), ShadowNoticeSequenceRangeRule(min=255, max=1000)],
    )


class ShadowNoticeStore(Protocol):
    """Keeps shadow notices by code."""

    def find(self, code: str) -> ShadowNotice | None: ...

    def save(self, item: ShadowNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowNotice]: ...


@dataclass
class MemoryShadowNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowNotice]
    order: list[str]

    def find(self, code: str) -> ShadowNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowNotice) -> None:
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

    def list(self) -> list[ShadowNotice]:
        out: list[ShadowNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_notice_store() -> ShadowNoticeStore:
    return MemoryShadowNoticeStore(items={}, order=[])


@dataclass
class CachedShadowNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowNoticeStore
    entries: dict[str, ShadowNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowNotice]:
        return self.inner.list()


def new_cached_shadow_notice_store(inner: MemoryShadowNoticeStore, ttl: int, clock: Clock) -> ShadowNoticeStore:
    return CachedShadowNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowNoticeQuery:
    """Selects shadow notices. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowNotice]) -> list[ShadowNotice]:
        matched: list[ShadowNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_notices(store: ShadowNoticeStore, query: ShadowNoticeQuery) -> list[ShadowNotice]:
    return query.apply(store.list())


class ShadowNoticeModifier(Protocol):
    """One step of the shadow notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowNotice, value: float) -> float: ...


@dataclass
class FlaggedShadowNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredShadowNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelShadowNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ShadowNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ShadowNoticeRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ShadowNotice, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class CapShadowNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumShadowNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ShadowNoticeEngine:
    """Runs the shadow notice steps in order and keeps a trace of each."""

    steps: list[ShadowNoticeModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowNotice) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[ShadowNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_notice_engine(flags: Registry) -> ShadowNoticeEngine:
    return ShadowNoticeEngine(
        steps=[FlaggedShadowNoticeAdjuster(flags=flags, flag="shadow-notice-manual", percent=-6.7), TieredShadowNoticeAdjuster(bounds=[478.0, 1874.0], rates=[1.09, 0.93]), LabelShadowNoticeAdjuster(factors={"east": 0.71, "west": 1.19, "north": 1.07}), ShadowNoticeRetriesOffsetAdjuster(weight=0.7), CapShadowNoticeAdjuster(cap=41908.0), MinimumShadowNoticeAdjuster(minimum=14.3)],
        trace=[],
        floor=1.5,
        ceiling=16570.4,
    )


@dataclass
class ShadowNoticeService:
    """Moves shadow notices through their life cycle and keeps a journal of what it did."""

    store: ShadowNoticeStore
    validator: ShadowNoticeValidator
    clock: Clock
    journal: list[str]
    engine: ShadowNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowNoticeStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowNoticeStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow notice {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_shadow_notice_service(store: ShadowNoticeStore, clock: Clock, flags: Registry) -> ShadowNoticeService:
    return ShadowNoticeService(
        store=store,
        validator=default_shadow_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_notice_engine(flags),
    )


def shadow_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_shadow_notice_code(code: str) -> str:
    """Puts a shadow notice code in its canonical SN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SN-"):
        return clean
    return f"SN-{clean.replace(' ', '-')}"


def classify_shadow_notice(score: float) -> str:
    """Names the band a shadow notice score falls in."""
    if score < 23.6:
        return "critical"
    if score < 31.9:
        return "minimal"
    if score < 74.7:
        return "watch"
    return "high"


def merge_shadow_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
