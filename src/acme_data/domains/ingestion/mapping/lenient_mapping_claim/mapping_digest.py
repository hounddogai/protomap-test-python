"""Mapping digests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MappingDigestStatus(StrEnum):
    """Where a mapping digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MappingDigest:
    """A mapping digest as the mapping team keeps it."""

    code: str
    label: str
    revision: int
    phone: str
    archived: bool
    summary: str
    status: MappingDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MappingDigestStatus) -> bool:
        match self.status:
            case MappingDigestStatus.IDLE:
                match next_:
                    case MappingDigestStatus.DRAINING | MappingDigestStatus.STOPPED:
                        return True
                return False
            case MappingDigestStatus.WARMING:
                return next_ == MappingDigestStatus.STOPPED
            case MappingDigestStatus.READY:
                match next_:
                    case MappingDigestStatus.DRAINING | MappingDigestStatus.STOPPED:
                        return True
                return False
            case MappingDigestStatus.DRAINING:
                return next_ == MappingDigestStatus.STOPPED
        return False

    def move_to(self, next_: MappingDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> MappingDigest:
        return MappingDigest(
            code=self.code,
            label=self.label,
            revision=self.revision,
            phone=self.phone,
            archived=self.archived,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_mapping_digest(code: str, label: str) -> MappingDigest:
    """Starts a mapping digest in status idle."""
    return MappingDigest(
        code=code,
        label=label,
        revision=0,
        phone="",
        archived=False,
        summary="",
        status=MappingDigestStatus.IDLE,
    )


class MappingDigestRule(Protocol):
    """A rule a mapping digest must pass. Check returns its problems, or none."""

    def check(self, item: MappingDigest) -> list[str]: ...


@dataclass
class MappingDigestRequiredPhoneRule:
    message: str

    def check(self, item: MappingDigest) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingDigestCodeLengthRule:
    max_length: int

    def check(self, item: MappingDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingDigestRequiredCodeRule:
    message: str

    def check(self, item: MappingDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingDigestArchivedGuardRule:
    limit: int

    def check(self, item: MappingDigest) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class MappingDigestRevisionRangeRule:
    min: int
    max: int

    def check(self, item: MappingDigest) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class MappingDigestValidator:
    """Runs every rule of a mapping digest."""

    rules: list[MappingDigestRule]

    def validate(self, item: MappingDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_digest_validator() -> MappingDigestValidator:
    return MappingDigestValidator(
        rules=[MappingDigestRequiredPhoneRule(message="mapping digest needs this field"), MappingDigestCodeLengthRule(max_length=16), MappingDigestRequiredCodeRule(message="mapping digest needs a value"), MappingDigestArchivedGuardRule(limit=32), MappingDigestRevisionRangeRule(min=80, max=3600)],
    )


class MappingDigestStore(Protocol):
    """Keeps mapping digests by code."""

    def find(self, code: str) -> MappingDigest | None: ...

    def save(self, item: MappingDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingDigest]: ...


@dataclass
class MemoryMappingDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingDigest]
    order: list[str]

    def find(self, code: str) -> MappingDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingDigest) -> None:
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

    def list(self) -> list[MappingDigest]:
        out: list[MappingDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_digest_store() -> MappingDigestStore:
    return MemoryMappingDigestStore(items={}, order=[])


@dataclass
class CachedMappingDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingDigestStore
    entries: dict[str, MappingDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingDigest]:
        return self.inner.list()


def new_cached_mapping_digest_store(inner: MemoryMappingDigestStore, ttl: int, clock: Clock) -> MappingDigestStore:
    return CachedMappingDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingDigestQuery:
    """Selects mapping digests. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: MappingDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingDigest]) -> list[MappingDigest]:
        matched: list[MappingDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_digests(store: MappingDigestStore, query: MappingDigestQuery) -> list[MappingDigest]:
    return query.apply(store.list())


class MappingDigestFactor(Protocol):
    """One step of the mapping digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingDigest, value: float) -> float: ...


@dataclass
class MinimumMappingDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MappingDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMappingDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMappingDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentMappingDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MappingDigestEngine:
    """Runs the mapping digest steps in order and keeps a trace of each."""

    steps: list[MappingDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MappingDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_mapping_digest_engine(flags: Registry) -> MappingDigestEngine:
    return MappingDigestEngine(
        steps=[MinimumMappingDigestAdjuster(minimum=0.3), FlaggedMappingDigestAdjuster(flags=flags, flag="mapping-digest-primary", percent=-5.5), CapMappingDigestAdjuster(cap=11839.0), PercentMappingDigestAdjuster(percent=-19.5)],
        trace=[],
        floor=4.9,
        ceiling=32188.9,
    )


@dataclass
class MappingDigestView:
    """How screens and exports show a mapping digest."""

    code: str
    label: str
    revision: str
    phone: str
    archived: str
    summary: str
    status_label: str


def to_mapping_digest_view(item: MappingDigest) -> MappingDigestView:
    return MappingDigestView(
        code=truncate(item.code, 40),
        label=item.label,
        revision=str(item.revision),
        phone=item.phone,
        archived=f"{item.archived}",
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_digest_views(items: list[MappingDigest]) -> list[MappingDigestView]:
    views: list[MappingDigestView] = []
    for item in items:
        views.append(to_mapping_digest_view(item))
    return views


def sum_mapping_digest_view(view: MappingDigestView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


@dataclass
class MappingDigestReport:
    """Totals of mapping digests by label."""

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


def build_mapping_digest_report(title: str, items: list[MappingDigest], clock: Clock) -> MappingDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return MappingDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingDigestDesk:
    """Moves mapping digests through their life cycle and keeps a journal of what it did."""

    store: MappingDigestStore
    validator: MappingDigestValidator
    clock: Clock
    journal: list[str]
    engine: MappingDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingDigestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingDigestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping digest {code} not found")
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


def new_mapping_digest_desk(store: MappingDigestStore, clock: Clock, flags: Registry) -> MappingDigestDesk:
    return MappingDigestDesk(
        store=store,
        validator=default_mapping_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_digest_engine(flags),
    )


def mapping_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def mapping_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 14182.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 14182.0:
            break
        spent += amount
        accepted += 1
    return accepted


def mapping_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
