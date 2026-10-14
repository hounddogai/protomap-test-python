"""Sync run notices: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class SyncRunNoticeStatus(StrEnum):
    """Where a sync run notice is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SyncRunNotice:
    """A sync run notice. Its code is unique within a tenant."""

    code: str
    label: str
    maximum: float
    rate: float
    visible: bool
    model_id: str
    owner_id: str
    contact_email: str
    country: str
    unit: str
    status: SyncRunNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunNoticeStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SyncRunNoticeStatus) -> bool:
        match self.status:
            case SyncRunNoticeStatus.REQUESTED:
                return next_ == SyncRunNoticeStatus.REVOKED
            case SyncRunNoticeStatus.GRANTED:
                match next_:
                    case SyncRunNoticeStatus.REVOKED:
                        return True
                return False
            case SyncRunNoticeStatus.REVOKED:
                match next_:
                    case SyncRunNoticeStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'sync run notice'} {self.code}"

    def projected_load(self) -> float:
        return round(self.maximum * self.rate, 2)

    def copy(self) -> SyncRunNotice:
        return SyncRunNotice(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            rate=self.rate,
            visible=self.visible,
            model_id=self.model_id,
            owner_id=self.owner_id,
            contact_email=self.contact_email,
            country=self.country,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_sync_run_notice(code: str, label: str) -> SyncRunNotice:
    """Starts a sync run notice in status requested."""
    return SyncRunNotice(
        code=code,
        label=label,
        maximum=0.0,
        rate=0.0,
        visible=False,
        model_id="",
        owner_id="",
        contact_email="",
        country="",
        unit="",
        status=SyncRunNoticeStatus.REQUESTED,
    )


class SyncRunNoticeRule(Protocol):
    """A rule a sync run notice must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunNotice) -> list[str]: ...


@dataclass
class SyncRunNoticeLabelLengthRule:
    max_length: int

    def check(self, item: SyncRunNotice) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunNoticeRequiredLabelRule:
    message: str

    def check(self, item: SyncRunNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunNoticeOwnerIdLengthRule:
    max_length: int

    def check(self, item: SyncRunNotice) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunNoticeRequiredOwnerIdRule:
    message: str

    def check(self, item: SyncRunNotice) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunNoticeRequiredModelIdRule:
    message: str

    def check(self, item: SyncRunNotice) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunNoticeValidator:
    """Runs every rule of a sync run notice."""

    rules: list[SyncRunNoticeRule]

    def validate(self, item: SyncRunNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_notice_validator() -> SyncRunNoticeValidator:
    return SyncRunNoticeValidator(
        rules=[SyncRunNoticeLabelLengthRule(max_length=3600), SyncRunNoticeRequiredLabelRule(message="sync run notice needs this field"), SyncRunNoticeOwnerIdLengthRule(max_length=80), SyncRunNoticeRequiredOwnerIdRule(message="sync run notice needs a value"), SyncRunNoticeRequiredModelIdRule(message="sync run notice needs an entry")],
    )


class SyncRunNoticeStore(Protocol):
    """Keeps sync run notices by code."""

    def find(self, code: str) -> SyncRunNotice | None: ...

    def save(self, item: SyncRunNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunNotice]: ...


@dataclass
class MemorySyncRunNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunNotice]
    order: list[str]

    def find(self, code: str) -> SyncRunNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunNotice) -> None:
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

    def list(self) -> list[SyncRunNotice]:
        out: list[SyncRunNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_notice_store() -> SyncRunNoticeStore:
    return MemorySyncRunNoticeStore(items={}, order=[])


@dataclass
class CachedSyncRunNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunNoticeStore
    entries: dict[str, SyncRunNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunNotice]:
        return self.inner.list()


def new_cached_sync_run_notice_store(inner: MemorySyncRunNoticeStore, ttl: int, clock: Clock) -> SyncRunNoticeStore:
    return CachedSyncRunNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunNoticeQuery:
    """Selects sync run notices. Empty fields match all."""

    country: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunNotice]) -> list[SyncRunNotice]:
        matched: list[SyncRunNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_notices(store: SyncRunNoticeStore, query: SyncRunNoticeQuery) -> list[SyncRunNotice]:
    return query.apply(store.list())


class SyncRunNoticeStep(Protocol):
    """One step of the sync run notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunNotice, value: float) -> float: ...


@dataclass
class MinimumSyncRunNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedSyncRunNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentSyncRunNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSyncRunNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SyncRunNoticeEngine:
    """Runs the sync run notice steps in order and keeps a trace of each."""

    steps: list[SyncRunNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SyncRunNotice) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[SyncRunNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_sync_run_notice_engine(flags: Registry) -> SyncRunNoticeEngine:
    return SyncRunNoticeEngine(
        steps=[MinimumSyncRunNoticeAdjuster(minimum=30.4), FlaggedSyncRunNoticeAdjuster(flags=flags, flag="sync-run-notice-manual", percent=-6.8), PercentSyncRunNoticeAdjuster(percent=-7.3), CapSyncRunNoticeAdjuster(cap=29981.0)],
        trace=[],
        floor=4.8,
        ceiling=73105.9,
    )


@dataclass
class SyncRunNoticeView:
    """How screens and exports show a sync run notice."""

    code: str
    label_text: str
    maximum: str
    rate: str
    visible: str
    model_id: str
    owner_id: str
    contact_email: str
    country: str
    unit_text: str
    status_label: str


def to_sync_run_notice_view(item: SyncRunNotice) -> SyncRunNoticeView:
    return SyncRunNoticeView(
        code=item.code,
        label_text=item.label,
        maximum=format(item.maximum, ".2f"),
        rate=format(item.rate, ".2f"),
        visible=f"{item.visible}",
        model_id=item.model_id,
        owner_id=truncate(item.owner_id, 80),
        contact_email=item.contact_email,
        country=item.country,
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_notice_views(items: list[SyncRunNotice]) -> list[SyncRunNoticeView]:
    views: list[SyncRunNoticeView] = []
    for item in items:
        views.append(to_sync_run_notice_view(item))
    return views


def sum_sync_run_notice_view(view: SyncRunNoticeView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_rate = float(view.rate)
    return parsed_maximum + parsed_rate


@dataclass
class SyncRunNoticeCoordinator:
    """Moves sync run notices through their life cycle and keeps a journal of what it did."""

    store: SyncRunNoticeStore
    validator: SyncRunNoticeValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunNoticeStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunNoticeStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run notice {code} not found")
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


def new_sync_run_notice_coordinator(
    store: SyncRunNoticeStore,
    clock: Clock,
    flags: Registry,
) -> SyncRunNoticeCoordinator:
    return SyncRunNoticeCoordinator(
        store=store,
        validator=default_sync_run_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_notice_engine(flags),
    )


def normalize_sync_run_notice_code(code: str) -> str:
    """Puts a sync run notice code in its canonical SRN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRN-"):
        return clean
    return f"SRN-{clean.replace(' ', '-')}"


def sync_run_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96849.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96849.0:
            break
        spent += amount
        accepted += 1
    return accepted
