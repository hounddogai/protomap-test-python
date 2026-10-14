"""Audit bundles: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditBundleStatus(StrEnum):
    """Where a audit bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AuditBundle:
    """A audit bundle as the audit team keeps it."""

    code: str
    name: str
    watermark: int
    dataset_id: str
    currency: str
    capacity: int
    tags: list[str]
    maximum: float
    job_id: str
    owner_team: str
    status: AuditBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AuditBundleStatus) -> bool:
        match self.status:
            case AuditBundleStatus.PLANNED:
                return next_ == AuditBundleStatus.SCHEDULED
            case AuditBundleStatus.SCHEDULED:
                return next_ == AuditBundleStatus.CANCELLED
            case AuditBundleStatus.IN_PROGRESS:
                return next_ == AuditBundleStatus.COMPLETED or next_ == AuditBundleStatus.CANCELLED
            case AuditBundleStatus.COMPLETED:
                match next_:
                    case AuditBundleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.watermark) - float(self.capacity), 2)

    def copy(self) -> AuditBundle:
        return AuditBundle(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            dataset_id=self.dataset_id,
            currency=self.currency,
            capacity=self.capacity,
            tags=self.tags,
            maximum=self.maximum,
            job_id=self.job_id,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_audit_bundle(code: str, name: str) -> AuditBundle:
    """Starts a audit bundle in status planned."""
    return AuditBundle(
        code=code,
        name=name,
        watermark=0,
        dataset_id="",
        currency="",
        capacity=0,
        tags=[],
        maximum=0.0,
        job_id="",
        owner_team="",
        status=AuditBundleStatus.PLANNED,
    )


class AuditBundleRule(Protocol):
    """A rule a audit bundle must pass. Check returns its problems, or none."""

    def check(self, item: AuditBundle) -> list[str]: ...


@dataclass
class AuditBundleAllowedNameRule:
    allowed: list[str]

    def check(self, item: AuditBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class AuditBundleDatasetIdLengthRule:
    max_length: int

    def check(self, item: AuditBundle) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditBundleRequiredDatasetIdRule:
    message: str

    def check(self, item: AuditBundle) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditBundleCapacityRangeRule:
    min: int
    max: int

    def check(self, item: AuditBundle) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditBundleValidator:
    """Runs every rule of a audit bundle."""

    rules: list[AuditBundleRule]

    def validate(self, item: AuditBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_bundle_validator() -> AuditBundleValidator:
    return AuditBundleValidator(
        rules=[AuditBundleAllowedNameRule(allowed=["primary", "adaptive"]), AuditBundleDatasetIdLengthRule(max_length=32), AuditBundleRequiredDatasetIdRule(message="audit bundle needs an entry"), AuditBundleCapacityRangeRule(min=16, max=16)],
    )


class AuditBundleStore(Protocol):
    """Keeps audit bundles by code."""

    def find(self, code: str) -> AuditBundle | None: ...

    def save(self, item: AuditBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditBundle]: ...


@dataclass
class MemoryAuditBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditBundle]
    order: list[str]

    def find(self, code: str) -> AuditBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditBundle) -> None:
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

    def list(self) -> list[AuditBundle]:
        out: list[AuditBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_bundle_store() -> AuditBundleStore:
    return MemoryAuditBundleStore(items={}, order=[])


@dataclass
class CachedAuditBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditBundleStore
    entries: dict[str, AuditBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditBundle]:
        return self.inner.list()


def new_cached_audit_bundle_store(inner: MemoryAuditBundleStore, ttl: int, clock: Clock) -> AuditBundleStore:
    return CachedAuditBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditBundleQuery:
    """Selects audit bundles. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AuditBundle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditBundle]) -> list[AuditBundle]:
        matched: list[AuditBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_bundles(store: AuditBundleStore, query: AuditBundleQuery) -> list[AuditBundle]:
    return query.apply(store.list())


class AuditBundleFactor(Protocol):
    """One step of the audit bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditBundle, value: float) -> float: ...


@dataclass
class PercentAuditBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAuditBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamAuditBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: AuditBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AuditBundleMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: AuditBundle, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class MinimumAuditBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapAuditBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AuditBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AuditBundleEngine:
    """Runs the audit bundle steps in order and keeps a trace of each."""

    steps: list[AuditBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditBundle) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_bundle_engine() -> AuditBundleEngine:
    return AuditBundleEngine(
        steps=[PercentAuditBundleAdjuster(percent=-18.9), RoundingAuditBundleAdjuster(step=0.05), OwnerTeamAuditBundleAdjuster(factors={"north": 0.94}), AuditBundleMaximumOffsetAdjuster(weight=1.53), MinimumAuditBundleAdjuster(minimum=10.9), CapAuditBundleAdjuster(cap=47639.0)],
        trace=[],
        floor=1.9,
        ceiling=63678.1,
    )


@dataclass
class AuditBundleReport:
    """Totals of audit bundles by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_audit_bundle_report(title: str, items: list[AuditBundle], clock: Clock) -> AuditBundleReport:
    groups: dict[str, list[AuditBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return AuditBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AuditBundleManager:
    """Moves audit bundles through their life cycle and keeps a journal of what it did."""

    store: AuditBundleStore
    validator: AuditBundleValidator
    clock: Clock
    journal: list[str]
    engine: AuditBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditBundleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditBundleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit bundle {code} not found")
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


def new_audit_bundle_manager(store: AuditBundleStore, clock: Clock) -> AuditBundleManager:
    return AuditBundleManager(
        store=store,
        validator=default_audit_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_audit_bundle_engine(),
    )


def probe_audit_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_audit_bundle_code(code: str) -> str:
    """Puts a audit bundle code in its canonical AB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AB-"):
        return clean
    return f"AB-{clean.replace(' ', '-')}"


def merge_audit_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
