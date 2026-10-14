"""Capped cell run slots: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class CappedCellRunSlotStatus(StrEnum):
    """Where a capped cell run slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedCellRunSlot:
    """One capped cell run slot, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    locale: str
    description: str
    bytes_scanned: int
    model_id: str
    external_ref: str
    status: CappedCellRunSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCellRunSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedCellRunSlotStatus) -> bool:
        match self.status:
            case CappedCellRunSlotStatus.REQUESTED:
                return next_ == CappedCellRunSlotStatus.GRANTED or next_ == CappedCellRunSlotStatus.REVOKED
            case CappedCellRunSlotStatus.GRANTED:
                match next_:
                    case CappedCellRunSlotStatus.REVOKED | CappedCellRunSlotStatus.EXPIRED:
                        return True
                return False
            case CappedCellRunSlotStatus.REVOKED:
                return next_ == CappedCellRunSlotStatus.EXPIRED
        return False

    def move_to(self, next_: CappedCellRunSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cell run slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped cell run slot'} {self.code}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> CappedCellRunSlot:
        return CappedCellRunSlot(
            code=self.code,
            name=self.name,
            summary=self.summary,
            locale=self.locale,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            model_id=self.model_id,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_cell_run_slot(code: str, name: str) -> CappedCellRunSlot:
    """Starts a capped cell run slot in status requested."""
    return CappedCellRunSlot(
        code=code,
        name=name,
        summary="",
        locale="",
        description="",
        bytes_scanned=0,
        model_id="",
        external_ref="",
        status=CappedCellRunSlotStatus.REQUESTED,
    )


class CappedCellRunSlotRule(Protocol):
    """A rule a capped cell run slot must pass. Check returns its problems, or none."""

    def check(self, item: CappedCellRunSlot) -> list[str]: ...


@dataclass
class CappedCellRunSlotRequiredLocaleRule:
    message: str

    def check(self, item: CappedCellRunSlot) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunSlotCodePrefixRule:
    prefix: str

    def check(self, item: CappedCellRunSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedCellRunSlotRequiredCodeRule:
    message: str

    def check(self, item: CappedCellRunSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunSlotRequiredSummaryRule:
    message: str

    def check(self, item: CappedCellRunSlot) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCellRunSlotLocaleLengthRule:
    max_length: int

    def check(self, item: CappedCellRunSlot) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCellRunSlotBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CappedCellRunSlot) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCellRunSlotValidator:
    """Runs every rule of a capped cell run slot."""

    rules: list[CappedCellRunSlotRule]

    def validate(self, item: CappedCellRunSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCellRunSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCellRunSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cell_run_slot_validator() -> CappedCellRunSlotValidator:
    return CappedCellRunSlotValidator(
        rules=[CappedCellRunSlotRequiredLocaleRule(message="capped cell run slot needs a value"), CappedCellRunSlotCodePrefixRule(prefix="ACM"), CappedCellRunSlotRequiredCodeRule(message="capped cell run slot needs this field"), CappedCellRunSlotRequiredSummaryRule(message="capped cell run slot needs a value"), CappedCellRunSlotLocaleLengthRule(max_length=80), CappedCellRunSlotBytesScannedRangeRule(min=16, max=16)],
    )


class CappedCellRunSlotStore(Protocol):
    """Keeps capped cell run slots by code."""

    def find(self, code: str) -> CappedCellRunSlot | None: ...

    def save(self, item: CappedCellRunSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCellRunSlot]: ...


@dataclass
class MemoryCappedCellRunSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCellRunSlot]
    order: list[str]

    def find(self, code: str) -> CappedCellRunSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCellRunSlot) -> None:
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

    def list(self) -> list[CappedCellRunSlot]:
        out: list[CappedCellRunSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cell_run_slot_store() -> CappedCellRunSlotStore:
    return MemoryCappedCellRunSlotStore(items={}, order=[])


@dataclass
class CachedCappedCellRunSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCellRunSlotStore
    entries: dict[str, CappedCellRunSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCellRunSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCellRunSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCellRunSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCellRunSlot]:
        return self.inner.list()


def new_cached_capped_cell_run_slot_store(
    inner: MemoryCappedCellRunSlotStore,
    ttl: int,
    clock: Clock,
) -> CappedCellRunSlotStore:
    return CachedCappedCellRunSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedCellRunSlotQuery:
    """Selects capped cell run slots. Empty fields match all."""

    locale: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCellRunSlot) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCellRunSlot]) -> list[CappedCellRunSlot]:
        matched: list[CappedCellRunSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cell_run_slots(
    store: CappedCellRunSlotStore,
    query: CappedCellRunSlotQuery,
) -> list[CappedCellRunSlot]:
    return query.apply(store.list())


class CappedCellRunSlotAdjuster(Protocol):
    """One step of the capped cell run slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCellRunSlot, value: float) -> float: ...


@dataclass
class CapCappedCellRunSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCellRunSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCappedCellRunSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCellRunSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedCellRunSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCellRunSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleCappedCellRunSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedCellRunSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCappedCellRunSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCellRunSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedCellRunSlotEngine:
    """Runs the capped cell run slot steps in order and keeps a trace of each."""

    steps: list[CappedCellRunSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedCellRunSlot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedCellRunSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_cell_run_slot_engine(flags: Registry) -> CappedCellRunSlotEngine:
    return CappedCellRunSlotEngine(
        steps=[CapCappedCellRunSlotAdjuster(cap=37321.0), MinimumCappedCellRunSlotAdjuster(minimum=37.9), PercentCappedCellRunSlotAdjuster(percent=-13.5), LocaleCappedCellRunSlotAdjuster(factors={"south": 1.04, "retail": 0.95, "central": 0.99}), FlaggedCappedCellRunSlotAdjuster(flags=flags, flag="capped-cell-run-slot-capped", percent=9.1)],
        trace=[],
        floor=3.7,
        ceiling=72554.5,
    )


@dataclass
class CappedCellRunSlotView:
    """How screens and exports show a capped cell run slot."""

    code_text: str
    name_text: str
    summary_text: str
    locale: str
    description: str
    bytes_scanned_text: str
    model_id: str
    external_ref: str
    status_label: str


def to_capped_cell_run_slot_view(item: CappedCellRunSlot) -> CappedCellRunSlotView:
    return CappedCellRunSlotView(
        code_text=item.code,
        name_text=item.name,
        summary_text=item.summary,
        locale=truncate(item.locale, 64),
        description=truncate(item.description, 64),
        bytes_scanned_text=str(item.bytes_scanned),
        model_id=truncate(item.model_id, 64),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_capped_cell_run_slot_views(items: list[CappedCellRunSlot]) -> list[CappedCellRunSlotView]:
    views: list[CappedCellRunSlotView] = []
    for item in items:
        views.append(to_capped_cell_run_slot_view(item))
    return views


def sum_capped_cell_run_slot_view(view: CappedCellRunSlotView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_bytes_scanned)


@dataclass
class CappedCellRunSlotDesk:
    """Moves capped cell run slots through their life cycle and keeps a journal of what it did."""

    store: CappedCellRunSlotStore
    validator: CappedCellRunSlotValidator
    clock: Clock
    journal: list[str]
    engine: CappedCellRunSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCellRunSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCellRunSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped cell run slot {code} not found")
        result = self.engine.compute(item)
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


def new_capped_cell_run_slot_desk(
    store: CappedCellRunSlotStore,
    clock: Clock,
    flags: Registry,
) -> CappedCellRunSlotDesk:
    return CappedCellRunSlotDesk(
        store=store,
        validator=default_capped_cell_run_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_cell_run_slot_engine(flags),
    )


def merge_capped_cell_run_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_cell_run_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13006.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13006.0:
            break
        spent += amount
        accepted += 1
    return accepted
