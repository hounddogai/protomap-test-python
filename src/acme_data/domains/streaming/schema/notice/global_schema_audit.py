"""Global schema audits: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.milestone.capped_dead_letter_policy import CappedDeadLetterPolicy
from acme_data.domains.streaming.dead_letter.milestone.scheduled_dead_letter_audit import (
    scheduled_dead_letter_audit_bucket,
)
from acme_data.domains.streaming.schema.milestone.schema_slot import schema_slot_weight
from acme_data.domains.streaming.schema.milestone.tiered_schema_agreement import TieredSchemaAgreement
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalSchemaAuditStatus(StrEnum):
    """Where a global schema audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalSchemaAudit:
    """One global schema audit, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    ends_at: int
    null_ratio: float
    status: GlobalSchemaAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalSchemaAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalSchemaAuditStatus) -> bool:
        match self.status:
            case GlobalSchemaAuditStatus.PLANNED:
                return next_ == GlobalSchemaAuditStatus.COMPLETED
            case GlobalSchemaAuditStatus.SCHEDULED:
                return next_ == GlobalSchemaAuditStatus.IN_PROGRESS
            case GlobalSchemaAuditStatus.IN_PROGRESS:
                match next_:
                    case GlobalSchemaAuditStatus.COMPLETED | GlobalSchemaAuditStatus.CANCELLED:
                        return True
                return False
            case GlobalSchemaAuditStatus.COMPLETED:
                match next_:
                    case GlobalSchemaAuditStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalSchemaAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schema audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(float(self.ends_at) - self.null_ratio, 2)

    def copy(self) -> GlobalSchemaAudit:
        return GlobalSchemaAudit(
            code=self.code,
            title=self.title,
            tags=self.tags,
            ends_at=self.ends_at,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_schema_audit(code: str, title: str) -> GlobalSchemaAudit:
    """Starts a global schema audit in status planned."""
    return GlobalSchemaAudit(
        code=code,
        title=title,
        tags=[],
        ends_at=0,
        null_ratio=0.0,
        status=GlobalSchemaAuditStatus.PLANNED,
    )


class GlobalSchemaAuditRule(Protocol):
    """A rule a global schema audit must pass. Check returns its problems, or none."""

    def check(self, item: GlobalSchemaAudit) -> list[str]: ...


@dataclass
class GlobalSchemaAuditTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalSchemaAudit) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalSchemaAuditCodePrefixRule:
    prefix: str

    def check(self, item: GlobalSchemaAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalSchemaAuditNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlobalSchemaAudit) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalSchemaAuditCodeLengthRule:
    max_length: int

    def check(self, item: GlobalSchemaAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalSchemaAuditAllowedTitleRule:
    allowed: list[str]

    def check(self, item: GlobalSchemaAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class GlobalSchemaAuditValidator:
    """Runs every rule of a global schema audit."""

    rules: list[GlobalSchemaAuditRule]

    def validate(self, item: GlobalSchemaAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalSchemaAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalSchemaAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_schema_audit_validator() -> GlobalSchemaAuditValidator:
    return GlobalSchemaAuditValidator(
        rules=[GlobalSchemaAuditTagsLimitRule(max_count=16, banned=[]), GlobalSchemaAuditCodePrefixRule(prefix="REF"), GlobalSchemaAuditNullRatioRangeRule(min=7.0, max=3946.5), GlobalSchemaAuditCodeLengthRule(max_length=64), GlobalSchemaAuditAllowedTitleRule(allowed=["primary", "default", "pending"])],
    )


class GlobalSchemaAuditStore(Protocol):
    """Keeps global schema audits by code."""

    def find(self, code: str) -> GlobalSchemaAudit | None: ...

    def save(self, item: GlobalSchemaAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalSchemaAudit]: ...


@dataclass
class MemoryGlobalSchemaAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalSchemaAudit]
    order: list[str]

    def find(self, code: str) -> GlobalSchemaAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalSchemaAudit) -> None:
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

    def list(self) -> list[GlobalSchemaAudit]:
        out: list[GlobalSchemaAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_schema_audit_store() -> GlobalSchemaAuditStore:
    return MemoryGlobalSchemaAuditStore(items={}, order=[])


@dataclass
class CachedGlobalSchemaAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalSchemaAuditStore
    entries: dict[str, GlobalSchemaAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalSchemaAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalSchemaAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalSchemaAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalSchemaAudit]:
        return self.inner.list()


def new_cached_global_schema_audit_store(
    inner: MemoryGlobalSchemaAuditStore,
    ttl: int,
    clock: Clock,
) -> GlobalSchemaAuditStore:
    return CachedGlobalSchemaAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalSchemaAuditQuery:
    """Selects global schema audits. Empty fields match all."""

    title: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalSchemaAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalSchemaAudit]) -> list[GlobalSchemaAudit]:
        matched: list[GlobalSchemaAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_schema_audits(
    store: GlobalSchemaAuditStore,
    query: GlobalSchemaAuditQuery,
) -> list[GlobalSchemaAudit]:
    return query.apply(store.list())


class GlobalSchemaAuditAdjuster(Protocol):
    """One step of the global schema audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalSchemaAudit, value: float) -> float: ...


@dataclass
class RoundingGlobalSchemaAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalSchemaAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleGlobalSchemaAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalSchemaAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapGlobalSchemaAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalSchemaAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumGlobalSchemaAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalSchemaAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalSchemaAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalSchemaAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlobalSchemaAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalSchemaAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalSchemaAuditEngine:
    """Runs the global schema audit steps in order and keeps a trace of each."""

    steps: list[GlobalSchemaAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalSchemaAudit) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalSchemaAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_schema_audit_engine(flags: Registry) -> GlobalSchemaAuditEngine:
    return GlobalSchemaAuditEngine(
        steps=[RoundingGlobalSchemaAuditAdjuster(step=0.05), TitleGlobalSchemaAuditAdjuster(factors={"retail": 0.99, "online": 1.02, "south": 1.22}), CapGlobalSchemaAuditAdjuster(cap=9768.0), MinimumGlobalSchemaAuditAdjuster(minimum=29.1), FlaggedGlobalSchemaAuditAdjuster(flags=flags, flag="global-schema-audit-tiered", percent=-6.3), PercentGlobalSchemaAuditAdjuster(percent=9.1)],
        trace=[],
        floor=0.1,
        ceiling=63324.8,
    )


@dataclass
class GlobalSchemaAuditView:
    """How screens and exports show a global schema audit."""

    code: str
    title: str
    ends_at_text: str
    null_ratio: str
    status_label: str


def to_global_schema_audit_view(item: GlobalSchemaAudit) -> GlobalSchemaAuditView:
    return GlobalSchemaAuditView(
        code=item.code,
        title=item.title,
        ends_at_text=str(item.ends_at),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_schema_audit_views(items: list[GlobalSchemaAudit]) -> list[GlobalSchemaAuditView]:
    views: list[GlobalSchemaAuditView] = []
    for item in items:
        views.append(to_global_schema_audit_view(item))
    return views


def sum_global_schema_audit_view(view: GlobalSchemaAuditView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_ends_at) + parsed_null_ratio


@dataclass
class GlobalSchemaAuditCoordinator:
    """Moves global schema audits through their life cycle and keeps a journal of what it did."""

    store: GlobalSchemaAuditStore
    validator: GlobalSchemaAuditValidator
    clock: Clock
    journal: list[str]
    engine: GlobalSchemaAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schema audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalSchemaAuditStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schema audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalSchemaAuditStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global schema audit {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_schema_audit_coordinator(
    store: GlobalSchemaAuditStore,
    clock: Clock,
    flags: Registry,
) -> GlobalSchemaAuditCoordinator:
    return GlobalSchemaAuditCoordinator(
        store=store,
        validator=default_global_schema_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_global_schema_audit_engine(flags),
    )


def global_schema_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_global_schema_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_schema_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_global_schema_audit_code(code: str) -> str:
    """Puts a global schema audit code in its canonical GSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GSA-"):
        return clean
    return f"GSA-{clean.replace(' ', '-')}"


def summarize_capped_dead_letter_policies_for_audit(items: list[CappedDeadLetterPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_global_schema_audits_from_policy(items: list[CappedDeadLetterPolicy]) -> list[GlobalSchemaAudit]:
    out: list[GlobalSchemaAudit] = []
    for item in items:
        derived = new_global_schema_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_global_schema_audit(item: GlobalSchemaAudit) -> str:
    return scheduled_dead_letter_audit_bucket(item.adjusted_load())


def summarize_tiered_schema_agreements_for_audit(items: list[TieredSchemaAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_global_schema_audits_from_agreement(items: list[TieredSchemaAgreement]) -> list[GlobalSchemaAudit]:
    out: list[GlobalSchemaAudit] = []
    for item in items:
        derived = new_global_schema_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_global_schema_audit_extra(item: GlobalSchemaAudit) -> float:
    return schema_slot_weight(7, True)
