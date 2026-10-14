"""Shadow slots: the record, its validation rules, stores, calculation, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.plan.shadow_quota import ShadowQuota
from acme_data.domains.mlops.shadow.plan.shadow_template import classify_shadow_template
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ShadowSlotStatus(StrEnum):
    """Where a shadow slot is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ShadowSlot:
    """A shadow slot as the shadow team keeps it."""

    code: str
    name: str
    contact_email: str
    checksum: str
    archived: bool
    summary: str
    owner_id: str
    attempts: int
    model_id: str
    status: ShadowSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowSlotStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ShadowSlotStatus) -> bool:
        match self.status:
            case ShadowSlotStatus.DRAFT:
                match next_:
                    case ShadowSlotStatus.SUSPENDED:
                        return True
                return False
            case ShadowSlotStatus.PENDING:
                match next_:
                    case ShadowSlotStatus.CLOSED:
                        return True
                return False
            case ShadowSlotStatus.ACTIVE:
                match next_:
                    case ShadowSlotStatus.CLOSED:
                        return True
                return False
            case ShadowSlotStatus.SUSPENDED:
                match next_:
                    case ShadowSlotStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'shadow slot'} {self.code}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> ShadowSlot:
        return ShadowSlot(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            checksum=self.checksum,
            archived=self.archived,
            summary=self.summary,
            owner_id=self.owner_id,
            attempts=self.attempts,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_shadow_slot(code: str, name: str) -> ShadowSlot:
    """Starts a shadow slot in status draft."""
    return ShadowSlot(
        code=code,
        name=name,
        contact_email="",
        checksum="",
        archived=False,
        summary="",
        owner_id="",
        attempts=0,
        model_id="",
        status=ShadowSlotStatus.DRAFT,
    )


class ShadowSlotRule(Protocol):
    """A rule a shadow slot must pass. Check returns its problems, or none."""

    def check(self, item: ShadowSlot) -> list[str]: ...


@dataclass
class ShadowSlotAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ShadowSlot) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ShadowSlotAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: ShadowSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is unknown"]
        return []


@dataclass
class ShadowSlotCodePrefixRule:
    prefix: str

    def check(self, item: ShadowSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowSlotChecksumLengthRule:
    max_length: int

    def check(self, item: ShadowSlot) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowSlotValidator:
    """Runs every rule of a shadow slot."""

    rules: list[ShadowSlotRule]

    def validate(self, item: ShadowSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_slot_validator() -> ShadowSlotValidator:
    return ShadowSlotValidator(
        rules=[ShadowSlotAttemptsRangeRule(min=64, max=255), ShadowSlotAllowedOwnerIdRule(allowed=[]), ShadowSlotCodePrefixRule(prefix="ACM"), ShadowSlotChecksumLengthRule(max_length=32)],
    )


class ShadowSlotStore(Protocol):
    """Keeps shadow slots by code."""

    def find(self, code: str) -> ShadowSlot | None: ...

    def save(self, item: ShadowSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowSlot]: ...


@dataclass
class MemoryShadowSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowSlot]
    order: list[str]

    def find(self, code: str) -> ShadowSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowSlot) -> None:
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

    def list(self) -> list[ShadowSlot]:
        out: list[ShadowSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_slot_store() -> ShadowSlotStore:
    return MemoryShadowSlotStore(items={}, order=[])


@dataclass
class CachedShadowSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowSlotStore
    entries: dict[str, ShadowSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowSlot]:
        return self.inner.list()


def new_cached_shadow_slot_store(inner: MemoryShadowSlotStore, ttl: int, clock: Clock) -> ShadowSlotStore:
    return CachedShadowSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowSlotQuery:
    """Selects shadow slots. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowSlot]) -> list[ShadowSlot]:
        matched: list[ShadowSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_slots(store: ShadowSlotStore, query: ShadowSlotQuery) -> list[ShadowSlot]:
    return query.apply(store.list())


class ShadowSlotModifier(Protocol):
    """One step of the shadow slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowSlot, value: float) -> float: ...


@dataclass
class TieredShadowSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumShadowSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ShadowSlotAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: ShadowSlot, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class CapShadowSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameShadowSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ShadowSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedShadowSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowSlotEngine:
    """Runs the shadow slot steps in order and keeps a trace of each."""

    steps: list[ShadowSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ShadowSlot) -> float:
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

    def evaluate_all(self, items: list[ShadowSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_shadow_slot_engine(flags: Registry) -> ShadowSlotEngine:
    return ShadowSlotEngine(
        steps=[TieredShadowSlotAdjuster(bounds=[1469.0, 6461.0, 8473.0], rates=[1.15, 1.08, 0.82]), MinimumShadowSlotAdjuster(minimum=14.9), ShadowSlotAttemptsOffsetAdjuster(weight=0.71), CapShadowSlotAdjuster(cap=9196.0), NameShadowSlotAdjuster(factors={"retail": 0.82}), FlaggedShadowSlotAdjuster(flags=flags, flag="shadow-slot-lenient", percent=1.7)],
        trace=[],
        floor=1.1,
        ceiling=70125.1,
    )


@dataclass
class ShadowSlotView:
    """How screens and exports show a shadow slot."""

    code: str
    name_text: str
    contact_email_text: str
    checksum: str
    archived: str
    summary: str
    owner_id: str
    attempts: str
    model_id: str
    status_label: str


def to_shadow_slot_view(item: ShadowSlot) -> ShadowSlotView:
    return ShadowSlotView(
        code=item.code,
        name_text=item.name,
        contact_email_text=truncate(item.contact_email, 80),
        checksum=item.checksum,
        archived=f"{item.archived}",
        summary=truncate(item.summary, 40),
        owner_id=item.owner_id,
        attempts=str(item.attempts),
        model_id=truncate(item.model_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_slot_views(items: list[ShadowSlot]) -> list[ShadowSlotView]:
    views: list[ShadowSlotView] = []
    for item in items:
        views.append(to_shadow_slot_view(item))
    return views


def sum_shadow_slot_view(view: ShadowSlotView) -> float:
    parsed_attempts = int(view.attempts)
    return float(parsed_attempts)


@dataclass
class ShadowSlotWorkflow:
    """Moves shadow slots through their life cycle and keeps a journal of what it did."""

    store: ShadowSlotStore
    validator: ShadowSlotValidator
    clock: Clock
    journal: list[str]
    engine: ShadowSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowSlotStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowSlotStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow slot {code} not found")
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


def new_shadow_slot_workflow(store: ShadowSlotStore, clock: Clock, flags: Registry) -> ShadowSlotWorkflow:
    return ShadowSlotWorkflow(
        store=store,
        validator=default_shadow_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_slot_engine(flags),
    )


def probe_shadow_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_shadow_slot(score: float) -> str:
    """Names the band a shadow slot score falls in."""
    if score < 30.2:
        return "elevated"
    if score < 70.7:
        return "critical"
    if score < 71.2:
        return "minimal"
    return "low"


def shadow_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def shadow_slot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_shadow_quotas_for_slot(items: list[ShadowQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_shadow_slots_from_quota(items: list[ShadowQuota]) -> list[ShadowSlot]:
    out: list[ShadowSlot] = []
    for item in items:
        derived = new_shadow_slot(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_shadow_slot(item: ShadowSlot) -> str:
    return classify_shadow_template(item.measured_value())
