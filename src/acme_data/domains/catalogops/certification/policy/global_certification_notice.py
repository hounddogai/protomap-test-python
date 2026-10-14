"""Global certification notices: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.score.adaptive_domain_agreement import (
    normalize_adaptive_domain_agreement_code,
)
from acme_data.domains.catalogops.domain.score.legacy_domain_tier import LegacyDomainTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalCertificationNoticeStatus(StrEnum):
    """Where a global certification notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalCertificationNotice:
    """A global certification notice. Its code is unique within a tenant."""

    code: str
    title: str
    priority: int
    contact_email: str
    expires_at: int
    timezone: str
    bytes_scanned: int
    phone: str
    updated_at: int
    starts_at: int
    schema_version: int
    status: GlobalCertificationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCertificationNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalCertificationNoticeStatus) -> bool:
        match self.status:
            case GlobalCertificationNoticeStatus.DRAFT:
                return next_ == GlobalCertificationNoticeStatus.ACTIVE or next_ == GlobalCertificationNoticeStatus.CLOSED
            case GlobalCertificationNoticeStatus.PENDING:
                return next_ == GlobalCertificationNoticeStatus.SUSPENDED
            case GlobalCertificationNoticeStatus.ACTIVE:
                match next_:
                    case GlobalCertificationNoticeStatus.SUSPENDED | GlobalCertificationNoticeStatus.CLOSED:
                        return True
                return False
            case GlobalCertificationNoticeStatus.SUSPENDED:
                return next_ == GlobalCertificationNoticeStatus.CLOSED
        return False

    def move_to(self, next_: GlobalCertificationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global certification notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'global certification notice'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.updated_at) - float(self.schema_version), 2)

    def copy(self) -> GlobalCertificationNotice:
        return GlobalCertificationNotice(
            code=self.code,
            title=self.title,
            priority=self.priority,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            phone=self.phone,
            updated_at=self.updated_at,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_certification_notice(code: str, title: str) -> GlobalCertificationNotice:
    """Starts a global certification notice in status draft."""
    return GlobalCertificationNotice(
        code=code,
        title=title,
        priority=0,
        contact_email="",
        expires_at=0,
        timezone="",
        bytes_scanned=0,
        phone="",
        updated_at=0,
        starts_at=0,
        schema_version=0,
        status=GlobalCertificationNoticeStatus.DRAFT,
    )


class GlobalCertificationNoticeRule(Protocol):
    """A rule a global certification notice must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCertificationNotice) -> list[str]: ...


@dataclass
class GlobalCertificationNoticeRequiredCodeRule:
    message: str

    def check(self, item: GlobalCertificationNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCertificationNoticeTimezoneLengthRule:
    max_length: int

    def check(self, item: GlobalCertificationNotice) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCertificationNoticeExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCertificationNotice) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCertificationNoticeUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCertificationNotice) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCertificationNoticeCodePrefixRule:
    prefix: str

    def check(self, item: GlobalCertificationNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalCertificationNoticeValidator:
    """Runs every rule of a global certification notice."""

    rules: list[GlobalCertificationNoticeRule]

    def validate(self, item: GlobalCertificationNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCertificationNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCertificationNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_certification_notice_validator() -> GlobalCertificationNoticeValidator:
    return GlobalCertificationNoticeValidator(
        rules=[GlobalCertificationNoticeRequiredCodeRule(message="global certification notice needs a value"), GlobalCertificationNoticeTimezoneLengthRule(max_length=80), GlobalCertificationNoticeExpiresAtRangeRule(min=120, max=86400), GlobalCertificationNoticeUpdatedAtRangeRule(min=16, max=3600), GlobalCertificationNoticeCodePrefixRule(prefix="X")],
    )


class GlobalCertificationNoticeStore(Protocol):
    """Keeps global certification notices by code."""

    def find(self, code: str) -> GlobalCertificationNotice | None: ...

    def save(self, item: GlobalCertificationNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCertificationNotice]: ...


@dataclass
class MemoryGlobalCertificationNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCertificationNotice]
    order: list[str]

    def find(self, code: str) -> GlobalCertificationNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCertificationNotice) -> None:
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

    def list(self) -> list[GlobalCertificationNotice]:
        out: list[GlobalCertificationNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_certification_notice_store() -> GlobalCertificationNoticeStore:
    return MemoryGlobalCertificationNoticeStore(items={}, order=[])


@dataclass
class CachedGlobalCertificationNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCertificationNoticeStore
    entries: dict[str, GlobalCertificationNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCertificationNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCertificationNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCertificationNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCertificationNotice]:
        return self.inner.list()


def new_cached_global_certification_notice_store(
    inner: MemoryGlobalCertificationNoticeStore,
    ttl: int,
    clock: Clock,
) -> GlobalCertificationNoticeStore:
    return CachedGlobalCertificationNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCertificationNoticeQuery:
    """Selects global certification notices. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCertificationNotice) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCertificationNotice]) -> list[GlobalCertificationNotice]:
        matched: list[GlobalCertificationNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_certification_notices(
    store: GlobalCertificationNoticeStore,
    query: GlobalCertificationNoticeQuery,
) -> list[GlobalCertificationNotice]:
    return query.apply(store.list())


class GlobalCertificationNoticeStep(Protocol):
    """One step of the global certification notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCertificationNotice, value: float) -> float: ...


@dataclass
class TitleGlobalCertificationNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalCertificationNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalCertificationNoticePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: GlobalCertificationNotice, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class RoundingGlobalCertificationNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCertificationNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalCertificationNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCertificationNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalCertificationNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCertificationNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalCertificationNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalCertificationNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalCertificationNoticeEngine:
    """Runs the global certification notice steps in order and keeps a trace of each."""

    steps: list[GlobalCertificationNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalCertificationNotice) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalCertificationNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_certification_notice_engine(flags: Registry) -> GlobalCertificationNoticeEngine:
    return GlobalCertificationNoticeEngine(
        steps=[TitleGlobalCertificationNoticeAdjuster(factors={"south": 0.73, "north": 1.14}), GlobalCertificationNoticePriorityOffsetAdjuster(weight=0.47), RoundingGlobalCertificationNoticeAdjuster(step=5.0), CapGlobalCertificationNoticeAdjuster(cap=28597.0), FlaggedGlobalCertificationNoticeAdjuster(flags=flags, flag="global-certification-notice-tiered", percent=-0.8), MinimumGlobalCertificationNoticeAdjuster(minimum=49.2)],
        trace=[],
        floor=1.0,
        ceiling=58086.5,
    )


@dataclass
class GlobalCertificationNoticeView:
    """How screens and exports show a global certification notice."""

    code: str
    title: str
    priority: str
    contact_email: str
    expires_at: str
    timezone: str
    bytes_scanned: str
    phone: str
    updated_at_text: str
    starts_at: str
    schema_version: str
    status_label: str


def to_global_certification_notice_view(item: GlobalCertificationNotice) -> GlobalCertificationNoticeView:
    return GlobalCertificationNoticeView(
        code=item.code,
        title=item.title,
        priority=str(item.priority),
        contact_email=truncate(item.contact_email, 120),
        expires_at=str(item.expires_at),
        timezone=truncate(item.timezone, 40),
        bytes_scanned=str(item.bytes_scanned),
        phone=item.phone,
        updated_at_text=str(item.updated_at),
        starts_at=str(item.starts_at),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_global_certification_notice_views(
    items: list[GlobalCertificationNotice],
) -> list[GlobalCertificationNoticeView]:
    views: list[GlobalCertificationNoticeView] = []
    for item in items:
        views.append(to_global_certification_notice_view(item))
    return views


def sum_global_certification_notice_view(view: GlobalCertificationNoticeView) -> float:
    parsed_priority = int(view.priority)
    parsed_expires_at = int(view.expires_at)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_priority) + float(parsed_expires_at) + float(parsed_bytes_scanned)


@dataclass
class GlobalCertificationNoticeManager:
    """Moves global certification notices through their life cycle and keeps a journal of what it did."""

    store: GlobalCertificationNoticeStore
    validator: GlobalCertificationNoticeValidator
    clock: Clock
    journal: list[str]
    engine: GlobalCertificationNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global certification notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCertificationNoticeStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global certification notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCertificationNoticeStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global certification notice {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_certification_notice_manager(
    store: GlobalCertificationNoticeStore,
    clock: Clock,
    flags: Registry,
) -> GlobalCertificationNoticeManager:
    return GlobalCertificationNoticeManager(
        store=store,
        validator=default_global_certification_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_global_certification_notice_engine(flags),
    )


def probe_global_certification_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-certification-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_certification_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37004.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37004.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_certification_notice_code(code: str) -> str:
    """Puts a global certification notice code in its canonical GCN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCN-"):
        return clean
    return f"GCN-{clean.replace(' ', '-')}"


def classify_global_certification_notice(score: float) -> str:
    """Names the band a global certification notice score falls in."""
    if score < 10.1:
        return "medium"
    if score < 19.7:
        return "watch"
    if score < 36.5:
        return "critical"
    return "low"


def summarize_legacy_domain_tiers_for_notice(items: list[LegacyDomainTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_global_certification_notices_from_tier(items: list[LegacyDomainTier]) -> list[GlobalCertificationNotice]:
    out: list[GlobalCertificationNotice] = []
    for item in items:
        derived = new_global_certification_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_global_certification_notice(item: GlobalCertificationNotice) -> str:
    return normalize_adaptive_domain_agreement_code(item.code)
