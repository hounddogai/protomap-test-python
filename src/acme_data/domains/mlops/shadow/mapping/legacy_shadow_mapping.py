"""Legacy shadow mappings: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyShadowMappingStatus(StrEnum):
    """Where a legacy shadow mapping is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyShadowMapping:
    """A legacy shadow mapping as the shadow team keeps it."""

    code: str
    name: str
    sequence: int
    attributes: dict[str, str]
    ceiling: float
    active: bool
    currency: str
    checksum: str
    priority: int
    unit: str
    status: LegacyShadowMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyShadowMappingStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyShadowMappingStatus) -> bool:
        match self.status:
            case LegacyShadowMappingStatus.REQUESTED:
                return next_ == LegacyShadowMappingStatus.EXPIRED
            case LegacyShadowMappingStatus.GRANTED:
                match next_:
                    case LegacyShadowMappingStatus.REVOKED | LegacyShadowMappingStatus.EXPIRED:
                        return True
                return False
            case LegacyShadowMappingStatus.REVOKED:
                return next_ == LegacyShadowMappingStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyShadowMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy shadow mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.ceiling - float(self.sequence), 2)

    def copy(self) -> LegacyShadowMapping:
        return LegacyShadowMapping(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            attributes=self.attributes,
            ceiling=self.ceiling,
            active=self.active,
            currency=self.currency,
            checksum=self.checksum,
            priority=self.priority,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_shadow_mapping(code: str, name: str) -> LegacyShadowMapping:
    """Starts a legacy shadow mapping in status requested."""
    return LegacyShadowMapping(
        code=code,
        name=name,
        sequence=0,
        attributes={},
        ceiling=0.0,
        active=False,
        currency="",
        checksum="",
        priority=0,
        unit="",
        status=LegacyShadowMappingStatus.REQUESTED,
    )


class LegacyShadowMappingRule(Protocol):
    """A rule a legacy shadow mapping must pass. Check returns its problems, or none."""

    def check(self, item: LegacyShadowMapping) -> list[str]: ...


@dataclass
class LegacyShadowMappingAllowedUnitRule:
    allowed: list[str]

    def check(self, item: LegacyShadowMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is missing"]
        return []


@dataclass
class LegacyShadowMappingRequiredCodeRule:
    message: str

    def check(self, item: LegacyShadowMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyShadowMappingSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyShadowMapping) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyShadowMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyShadowMapping) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class LegacyShadowMappingCurrencyLengthRule:
    max_length: int

    def check(self, item: LegacyShadowMapping) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyShadowMappingValidator:
    """Runs every rule of a legacy shadow mapping."""

    rules: list[LegacyShadowMappingRule]

    def validate(self, item: LegacyShadowMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyShadowMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyShadowMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_shadow_mapping_validator() -> LegacyShadowMappingValidator:
    return LegacyShadowMappingValidator(
        rules=[LegacyShadowMappingAllowedUnitRule(allowed=["fallback", "weighted", "rolling"]), LegacyShadowMappingRequiredCodeRule(message="legacy shadow mapping needs a value"), LegacyShadowMappingSequenceRangeRule(min=32, max=1000), LegacyShadowMappingPriorityRangeRule(min=16, max=86400), LegacyShadowMappingCurrencyLengthRule(max_length=64)],
    )


class LegacyShadowMappingStore(Protocol):
    """Keeps legacy shadow mappings by code."""

    def find(self, code: str) -> LegacyShadowMapping | None: ...

    def save(self, item: LegacyShadowMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyShadowMapping]: ...


@dataclass
class MemoryLegacyShadowMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyShadowMapping]
    order: list[str]

    def find(self, code: str) -> LegacyShadowMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyShadowMapping) -> None:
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

    def list(self) -> list[LegacyShadowMapping]:
        out: list[LegacyShadowMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_shadow_mapping_store() -> LegacyShadowMappingStore:
    return MemoryLegacyShadowMappingStore(items={}, order=[])


@dataclass
class CachedLegacyShadowMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyShadowMappingStore
    entries: dict[str, LegacyShadowMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyShadowMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyShadowMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyShadowMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyShadowMapping]:
        return self.inner.list()


def new_cached_legacy_shadow_mapping_store(
    inner: MemoryLegacyShadowMappingStore,
    ttl: int,
    clock: Clock,
) -> LegacyShadowMappingStore:
    return CachedLegacyShadowMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyShadowMappingQuery:
    """Selects legacy shadow mappings. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyShadowMapping) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyShadowMapping]) -> list[LegacyShadowMapping]:
        matched: list[LegacyShadowMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_shadow_mappings(
    store: LegacyShadowMappingStore,
    query: LegacyShadowMappingQuery,
) -> list[LegacyShadowMapping]:
    return query.apply(store.list())


@dataclass
class LegacyShadowMappingReport:
    """Totals of legacy shadow mappings by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_legacy_shadow_mapping_report(
    title: str,
    items: list[LegacyShadowMapping],
    clock: Clock,
) -> LegacyShadowMappingReport:
    groups: dict[str, list[LegacyShadowMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyShadowMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return LegacyShadowMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_shadow_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_shadow_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-shadow-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_shadow_mapping(score: float) -> str:
    """Names the band a legacy shadow mapping score falls in."""
    if score < 20.0:
        return "low"
    if score < 35.1:
        return "ok"
    if score < 44.1:
        return "critical"
    if score < 50.1:
        return "watch"
    return "elevated"


def normalize_legacy_shadow_mapping_code(code: str) -> str:
    """Puts a legacy shadow mapping code in its canonical LSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSM-"):
        return clean
    return f"LSM-{clean.replace(' ', '-')}"
