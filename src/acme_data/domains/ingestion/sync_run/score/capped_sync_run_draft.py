"""Capped sync run drafts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedSyncRunDraftStatus(StrEnum):
    """Where a capped sync run draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedSyncRunDraft:
    """A capped sync run draft. Its code is unique within a tenant."""

    code: str
    title: str
    maximum: float
    channel: str
    contact_email: str
    status: CappedSyncRunDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSyncRunDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedSyncRunDraftStatus) -> bool:
        match self.status:
            case CappedSyncRunDraftStatus.PROPOSED:
                match next_:
                    case CappedSyncRunDraftStatus.APPROVED | CappedSyncRunDraftStatus.REJECTED:
                        return True
                return False
            case CappedSyncRunDraftStatus.APPROVED:
                return next_ == CappedSyncRunDraftStatus.WITHDRAWN
            case CappedSyncRunDraftStatus.REJECTED:
                match next_:
                    case CappedSyncRunDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedSyncRunDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped sync run draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped sync run draft'} {self.code}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> CappedSyncRunDraft:
        return CappedSyncRunDraft(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            channel=self.channel,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_sync_run_draft(code: str, title: str) -> CappedSyncRunDraft:
    """Starts a capped sync run draft in status proposed."""
    return CappedSyncRunDraft(
        code=code,
        title=title,
        maximum=0.0,
        channel="",
        contact_email="",
        status=CappedSyncRunDraftStatus.PROPOSED,
    )


class CappedSyncRunDraftRule(Protocol):
    """A rule a capped sync run draft must pass. Check returns its problems, or none."""

    def check(self, item: CappedSyncRunDraft) -> list[str]: ...


@dataclass
class CappedSyncRunDraftRequiredContactEmailRule:
    message: str

    def check(self, item: CappedSyncRunDraft) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSyncRunDraftTitleLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunDraftContactEmailLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunDraft) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunDraftCodeLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunDraftCodePrefixRule:
    prefix: str

    def check(self, item: CappedSyncRunDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedSyncRunDraftChannelLengthRule:
    max_length: int

    def check(self, item: CappedSyncRunDraft) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSyncRunDraftValidator:
    """Runs every rule of a capped sync run draft."""

    rules: list[CappedSyncRunDraftRule]

    def validate(self, item: CappedSyncRunDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedSyncRunDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedSyncRunDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_sync_run_draft_validator() -> CappedSyncRunDraftValidator:
    return CappedSyncRunDraftValidator(
        rules=[CappedSyncRunDraftRequiredContactEmailRule(message="capped sync run draft needs an entry"), CappedSyncRunDraftTitleLengthRule(max_length=120), CappedSyncRunDraftContactEmailLengthRule(max_length=3600), CappedSyncRunDraftCodeLengthRule(max_length=32), CappedSyncRunDraftCodePrefixRule(prefix="ACM"), CappedSyncRunDraftChannelLengthRule(max_length=3600)],
    )


class CappedSyncRunDraftStore(Protocol):
    """Keeps capped sync run drafts by code."""

    def find(self, code: str) -> CappedSyncRunDraft | None: ...

    def save(self, item: CappedSyncRunDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedSyncRunDraft]: ...


@dataclass
class MemoryCappedSyncRunDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedSyncRunDraft]
    order: list[str]

    def find(self, code: str) -> CappedSyncRunDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedSyncRunDraft) -> None:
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

    def list(self) -> list[CappedSyncRunDraft]:
        out: list[CappedSyncRunDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_sync_run_draft_store() -> CappedSyncRunDraftStore:
    return MemoryCappedSyncRunDraftStore(items={}, order=[])


@dataclass
class CachedCappedSyncRunDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedSyncRunDraftStore
    entries: dict[str, CappedSyncRunDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedSyncRunDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedSyncRunDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedSyncRunDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedSyncRunDraft]:
        return self.inner.list()


def new_cached_capped_sync_run_draft_store(
    inner: MemoryCappedSyncRunDraftStore,
    ttl: int,
    clock: Clock,
) -> CappedSyncRunDraftStore:
    return CachedCappedSyncRunDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedSyncRunDraftQuery:
    """Selects capped sync run drafts. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedSyncRunDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedSyncRunDraft]) -> list[CappedSyncRunDraft]:
        matched: list[CappedSyncRunDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_sync_run_drafts(
    store: CappedSyncRunDraftStore,
    query: CappedSyncRunDraftQuery,
) -> list[CappedSyncRunDraft]:
    return query.apply(store.list())


class CappedSyncRunDraftModifier(Protocol):
    """One step of the capped sync run draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedSyncRunDraft, value: float) -> float: ...


@dataclass
class RoundingCappedSyncRunDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedSyncRunDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCappedSyncRunDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedSyncRunDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCappedSyncRunDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedSyncRunDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedSyncRunDraftMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: CappedSyncRunDraft, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class ChannelCappedSyncRunDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CappedSyncRunDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCappedSyncRunDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedSyncRunDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedSyncRunDraftEngine:
    """Runs the capped sync run draft steps in order and keeps a trace of each."""

    steps: list[CappedSyncRunDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedSyncRunDraft) -> float:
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

    def evaluate_all(self, items: list[CappedSyncRunDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_sync_run_draft_engine() -> CappedSyncRunDraftEngine:
    return CappedSyncRunDraftEngine(
        steps=[RoundingCappedSyncRunDraftAdjuster(step=1.0), CapCappedSyncRunDraftAdjuster(cap=29385.0), TieredCappedSyncRunDraftAdjuster(bounds=[2184.0, 2660.0, 9723.0], rates=[1.03, 1.1, 0.88]), CappedSyncRunDraftMaximumOffsetAdjuster(weight=1.73), ChannelCappedSyncRunDraftAdjuster(factors={"east": 0.9, "online": 0.83}), MinimumCappedSyncRunDraftAdjuster(minimum=12.3)],
        trace=[],
        floor=0.7,
        ceiling=93154.6,
    )


@dataclass
class CappedSyncRunDraftCoordinator:
    """Moves capped sync run drafts through their life cycle and keeps a journal of what it did."""

    store: CappedSyncRunDraftStore
    validator: CappedSyncRunDraftValidator
    clock: Clock
    journal: list[str]
    engine: CappedSyncRunDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped sync run draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedSyncRunDraftStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped sync run draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedSyncRunDraftStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped sync run draft {code} not found")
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


def new_capped_sync_run_draft_coordinator(
    store: CappedSyncRunDraftStore,
    clock: Clock,
) -> CappedSyncRunDraftCoordinator:
    return CappedSyncRunDraftCoordinator(
        store=store,
        validator=default_capped_sync_run_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_sync_run_draft_engine(),
    )


def capped_sync_run_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_sync_run_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_capped_sync_run_draft(score: float) -> str:
    """Names the band a capped sync run draft score falls in."""
    if score < 87.5:
        return "critical"
    if score < 90.9:
        return "ok"
    return "low"
