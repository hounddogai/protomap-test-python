"""Regional certification drafts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class RegionalCertificationDraftStatus(StrEnum):
    """Where a regional certification draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalCertificationDraft:
    """The record of a regional certification draft and its current status."""

    code: str
    name: str
    cost: float
    weight: float
    row_count: int
    status: RegionalCertificationDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCertificationDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalCertificationDraftStatus) -> bool:
        match self.status:
            case RegionalCertificationDraftStatus.NEW:
                match next_:
                    case RegionalCertificationDraftStatus.DONE | RegionalCertificationDraftStatus.FAILED:
                        return True
                return False
            case RegionalCertificationDraftStatus.QUEUED:
                return next_ == RegionalCertificationDraftStatus.RUNNING or next_ == RegionalCertificationDraftStatus.FAILED
            case RegionalCertificationDraftStatus.RUNNING:
                return next_ == RegionalCertificationDraftStatus.DONE
            case RegionalCertificationDraftStatus.DONE:
                return next_ == RegionalCertificationDraftStatus.FAILED
        return False

    def move_to(self, next_: RegionalCertificationDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional certification draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional certification draft'} {self.code}"

    def net_total(self) -> float:
        return round(self.weight + float(self.row_count), 2)

    def copy(self) -> RegionalCertificationDraft:
        return RegionalCertificationDraft(
            code=self.code,
            name=self.name,
            cost=self.cost,
            weight=self.weight,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_certification_draft(code: str, name: str) -> RegionalCertificationDraft:
    """Starts a regional certification draft in status new."""
    return RegionalCertificationDraft(
        code=code,
        name=name,
        cost=0.0,
        weight=0.0,
        row_count=0,
        status=RegionalCertificationDraftStatus.NEW,
    )


class RegionalCertificationDraftRule(Protocol):
    """A rule a regional certification draft must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCertificationDraft) -> list[str]: ...


@dataclass
class RegionalCertificationDraftAllowedNameRule:
    allowed: list[str]

    def check(self, item: RegionalCertificationDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class RegionalCertificationDraftRequiredNameRule:
    message: str

    def check(self, item: RegionalCertificationDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCertificationDraftNameLengthRule:
    max_length: int

    def check(self, item: RegionalCertificationDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCertificationDraftValidator:
    """Runs every rule of a regional certification draft."""

    rules: list[RegionalCertificationDraftRule]

    def validate(self, item: RegionalCertificationDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalCertificationDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCertificationDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_certification_draft_validator() -> RegionalCertificationDraftValidator:
    return RegionalCertificationDraftValidator(
        rules=[RegionalCertificationDraftAllowedNameRule(allowed=["fallback", "default"]), RegionalCertificationDraftRequiredNameRule(message="regional certification draft needs a value"), RegionalCertificationDraftNameLengthRule(max_length=16)],
    )


class RegionalCertificationDraftStore(Protocol):
    """Keeps regional certification drafts by code."""

    def find(self, code: str) -> RegionalCertificationDraft | None: ...

    def save(self, item: RegionalCertificationDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCertificationDraft]: ...


@dataclass
class MemoryRegionalCertificationDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCertificationDraft]
    order: list[str]

    def find(self, code: str) -> RegionalCertificationDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCertificationDraft) -> None:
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

    def list(self) -> list[RegionalCertificationDraft]:
        out: list[RegionalCertificationDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_certification_draft_store() -> RegionalCertificationDraftStore:
    return MemoryRegionalCertificationDraftStore(items={}, order=[])


@dataclass
class CachedRegionalCertificationDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCertificationDraftStore
    entries: dict[str, RegionalCertificationDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCertificationDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCertificationDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCertificationDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCertificationDraft]:
        return self.inner.list()


def new_cached_regional_certification_draft_store(
    inner: MemoryRegionalCertificationDraftStore,
    ttl: int,
    clock: Clock,
) -> RegionalCertificationDraftStore:
    return CachedRegionalCertificationDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCertificationDraftQuery:
    """Selects regional certification drafts. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCertificationDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCertificationDraft]) -> list[RegionalCertificationDraft]:
        matched: list[RegionalCertificationDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_certification_drafts(
    store: RegionalCertificationDraftStore,
    query: RegionalCertificationDraftQuery,
) -> list[RegionalCertificationDraft]:
    return query.apply(store.list())


class RegionalCertificationDraftAdjuster(Protocol):
    """One step of the regional certification draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCertificationDraft, value: float) -> float: ...


@dataclass
class RoundingRegionalCertificationDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalCertificationDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalCertificationDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCertificationDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameRegionalCertificationDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalCertificationDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalCertificationDraftEngine:
    """Runs the regional certification draft steps in order and keeps a trace of each."""

    steps: list[RegionalCertificationDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalCertificationDraft) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalCertificationDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_certification_draft_engine() -> RegionalCertificationDraftEngine:
    return RegionalCertificationDraftEngine(
        steps=[RoundingRegionalCertificationDraftAdjuster(step=5.0), PercentRegionalCertificationDraftAdjuster(percent=18.8), NameRegionalCertificationDraftAdjuster(factors={"west": 0.93})],
        trace=[],
        floor=3.1,
        ceiling=71897.1,
    )


@dataclass
class RegionalCertificationDraftCoordinator:
    """Moves regional certification drafts through their life cycle and keeps a journal of what it did."""

    store: RegionalCertificationDraftStore
    validator: RegionalCertificationDraftValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCertificationDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional certification draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCertificationDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional certification draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCertificationDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional certification draft {code} not found")
        result = self.engine.compute(item)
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


def new_regional_certification_draft_coordinator(
    store: RegionalCertificationDraftStore,
    clock: Clock,
) -> RegionalCertificationDraftCoordinator:
    return RegionalCertificationDraftCoordinator(
        store=store,
        validator=default_regional_certification_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_certification_draft_engine(),
    )


def merge_regional_certification_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_regional_certification_draft_code(code: str) -> str:
    """Puts a regional certification draft code in its canonical RCD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCD-"):
        return clean
    return f"RCD-{clean.replace(' ', '-')}"


def regional_certification_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
