"""Domain quotas: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class DomainQuotaStatus(StrEnum):
    """Where a domain quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DomainQuota:
    """One domain quota, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    approved: bool
    attributes: dict[str, str]
    owner_team: str
    active: bool
    limit: int
    sequence: int
    ratio: float
    status: DomainQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DomainQuotaStatus) -> bool:
        match self.status:
            case DomainQuotaStatus.NEW:
                return next_ == DomainQuotaStatus.FAILED
            case DomainQuotaStatus.QUEUED:
                return next_ == DomainQuotaStatus.DONE
            case DomainQuotaStatus.RUNNING:
                match next_:
                    case DomainQuotaStatus.FAILED:
                        return True
                return False
            case DomainQuotaStatus.DONE:
                match next_:
                    case DomainQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DomainQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(self.ratio + float(self.sequence), 2)

    def copy(self) -> DomainQuota:
        return DomainQuota(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            approved=self.approved,
            attributes=self.attributes,
            owner_team=self.owner_team,
            active=self.active,
            limit=self.limit,
            sequence=self.sequence,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_domain_quota(code: str, name: str) -> DomainQuota:
    """Starts a domain quota in status new."""
    return DomainQuota(
        code=code,
        name=name,
        external_ref="",
        approved=False,
        attributes={},
        owner_team="",
        active=False,
        limit=0,
        sequence=0,
        ratio=0.0,
        status=DomainQuotaStatus.NEW,
    )


class DomainQuotaRule(Protocol):
    """A rule a domain quota must pass. Check returns its problems, or none."""

    def check(self, item: DomainQuota) -> list[str]: ...


@dataclass
class DomainQuotaLimitRangeRule:
    min: int
    max: int

    def check(self, item: DomainQuota) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainQuotaSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DomainQuota) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainQuotaApprovedGuardRule:
    limit: int

    def check(self, item: DomainQuota) -> list[str]:
        if item.approved and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while approved"]
        return []


@dataclass
class DomainQuotaCodeLengthRule:
    max_length: int

    def check(self, item: DomainQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainQuotaOwnerTeamLengthRule:
    max_length: int

    def check(self, item: DomainQuota) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainQuotaRatioRangeRule:
    min: float
    max: float

    def check(self, item: DomainQuota) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainQuotaValidator:
    """Runs every rule of a domain quota."""

    rules: list[DomainQuotaRule]

    def validate(self, item: DomainQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_quota_validator() -> DomainQuotaValidator:
    return DomainQuotaValidator(
        rules=[DomainQuotaLimitRangeRule(min=1000, max=3600), DomainQuotaSequenceRangeRule(min=16, max=1000), DomainQuotaApprovedGuardRule(limit=120), DomainQuotaCodeLengthRule(max_length=86400), DomainQuotaOwnerTeamLengthRule(max_length=3600), DomainQuotaRatioRangeRule(min=5.6, max=211.8)],
    )


class DomainQuotaStore(Protocol):
    """Keeps domain quotas by code."""

    def find(self, code: str) -> DomainQuota | None: ...

    def save(self, item: DomainQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainQuota]: ...


@dataclass
class MemoryDomainQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainQuota]
    order: list[str]

    def find(self, code: str) -> DomainQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainQuota) -> None:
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

    def list(self) -> list[DomainQuota]:
        out: list[DomainQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_quota_store() -> DomainQuotaStore:
    return MemoryDomainQuotaStore(items={}, order=[])


@dataclass
class CachedDomainQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainQuotaStore
    entries: dict[str, DomainQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainQuota]:
        return self.inner.list()


def new_cached_domain_quota_store(inner: MemoryDomainQuotaStore, ttl: int, clock: Clock) -> DomainQuotaStore:
    return CachedDomainQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainQuotaQuery:
    """Selects domain quotas. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: DomainQuota) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainQuota]) -> list[DomainQuota]:
        matched: list[DomainQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_quotas(store: DomainQuotaStore, query: DomainQuotaQuery) -> list[DomainQuota]:
    return query.apply(store.list())


class DomainQuotaModifier(Protocol):
    """One step of the domain quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainQuota, value: float) -> float: ...


@dataclass
class DomainQuotaSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: DomainQuota, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CapDomainQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDomainQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDomainQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DomainQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDomainQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DomainQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDomainQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DomainQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DomainQuotaEngine:
    """Runs the domain quota steps in order and keeps a trace of each."""

    steps: list[DomainQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DomainQuota) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_domain_quota_engine(flags: Registry) -> DomainQuotaEngine:
    return DomainQuotaEngine(
        steps=[DomainQuotaSequenceOffsetAdjuster(weight=0.13), CapDomainQuotaAdjuster(cap=7887.0), RoundingDomainQuotaAdjuster(step=1.0), PercentDomainQuotaAdjuster(percent=-6.2), TieredDomainQuotaAdjuster(bounds=[249.0, 1967.0, 4740.0, 8583.0], rates=[0.92, 1.0, 1.09, 0.95]), FlaggedDomainQuotaAdjuster(flags=flags, flag="domain-quota-legacy", percent=-2.0)],
        trace=[],
        floor=2.0,
        ceiling=82283.8,
    )


@dataclass
class DomainQuotaView:
    """How screens and exports show a domain quota."""

    code_text: str
    name: str
    external_ref: str
    approved: str
    owner_team: str
    active_text: str
    limit_text: str
    sequence: str
    ratio_text: str
    status_label: str


def to_domain_quota_view(item: DomainQuota) -> DomainQuotaView:
    return DomainQuotaView(
        code_text=item.code,
        name=item.name,
        external_ref=item.external_ref,
        approved=f"{item.approved}",
        owner_team=item.owner_team,
        active_text=f"{item.active}",
        limit_text=str(item.limit),
        sequence=str(item.sequence),
        ratio_text=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_domain_quota_views(items: list[DomainQuota]) -> list[DomainQuotaView]:
    views: list[DomainQuotaView] = []
    for item in items:
        views.append(to_domain_quota_view(item))
    return views


def sum_domain_quota_view(view: DomainQuotaView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_sequence = int(view.sequence)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_limit) + float(parsed_sequence) + parsed_ratio


@dataclass
class DomainQuotaCoordinator:
    """Moves domain quotas through their life cycle and keeps a journal of what it did."""

    store: DomainQuotaStore
    validator: DomainQuotaValidator
    clock: Clock
    journal: list[str]
    engine: DomainQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain quota {code} not found")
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


def new_domain_quota_coordinator(store: DomainQuotaStore, clock: Clock, flags: Registry) -> DomainQuotaCoordinator:
    return DomainQuotaCoordinator(
        store=store,
        validator=default_domain_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_domain_quota_engine(flags),
    )


def domain_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43825.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43825.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_domain_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_domain_quota_code(code: str) -> str:
    """Puts a domain quota code in its canonical DQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DQ-"):
        return clean
    return f"DQ-{clean.replace(' ', '-')}"


def domain_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.78
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
