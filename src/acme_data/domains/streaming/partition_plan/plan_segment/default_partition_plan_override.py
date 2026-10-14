"""Default partition plan overrides: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.digest.rolling_schema_digest import (
    RollingSchemaDigest,
    rolling_schema_digest_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultPartitionPlanOverrideStatus(StrEnum):
    """Where a default partition plan override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultPartitionPlanOverride:
    """One default partition plan override, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    bytes_scanned: int
    schema_version: int
    status: DefaultPartitionPlanOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultPartitionPlanOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultPartitionPlanOverrideStatus) -> bool:
        match self.status:
            case DefaultPartitionPlanOverrideStatus.DRAFT:
                match next_:
                    case DefaultPartitionPlanOverrideStatus.PENDING:
                        return True
                return False
            case DefaultPartitionPlanOverrideStatus.PENDING:
                match next_:
                    case DefaultPartitionPlanOverrideStatus.SUSPENDED | DefaultPartitionPlanOverrideStatus.CLOSED:
                        return True
                return False
            case DefaultPartitionPlanOverrideStatus.ACTIVE:
                return next_ == DefaultPartitionPlanOverrideStatus.SUSPENDED or next_ == DefaultPartitionPlanOverrideStatus.CLOSED
            case DefaultPartitionPlanOverrideStatus.SUSPENDED:
                return next_ == DefaultPartitionPlanOverrideStatus.CLOSED
        return False

    def move_to(self, next_: DefaultPartitionPlanOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default partition plan override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(float(self.bytes_scanned) + float(self.schema_version), 2)

    def copy(self) -> DefaultPartitionPlanOverride:
        return DefaultPartitionPlanOverride(
            code=self.code,
            name=self.name,
            column=self.column,
            bytes_scanned=self.bytes_scanned,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_partition_plan_override(code: str, name: str) -> DefaultPartitionPlanOverride:
    """Starts a default partition plan override in status draft."""
    return DefaultPartitionPlanOverride(
        code=code,
        name=name,
        column="",
        bytes_scanned=0,
        schema_version=0,
        status=DefaultPartitionPlanOverrideStatus.DRAFT,
    )


class DefaultPartitionPlanOverrideRule(Protocol):
    """A rule a default partition plan override must pass. Check returns its problems, or none."""

    def check(self, item: DefaultPartitionPlanOverride) -> list[str]: ...


@dataclass
class DefaultPartitionPlanOverrideRequiredColumnRule:
    message: str

    def check(self, item: DefaultPartitionPlanOverride) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPartitionPlanOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultPartitionPlanOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class DefaultPartitionPlanOverrideCodeLengthRule:
    max_length: int

    def check(self, item: DefaultPartitionPlanOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPartitionPlanOverrideValidator:
    """Runs every rule of a default partition plan override."""

    rules: list[DefaultPartitionPlanOverrideRule]

    def validate(self, item: DefaultPartitionPlanOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultPartitionPlanOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultPartitionPlanOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_partition_plan_override_validator() -> DefaultPartitionPlanOverrideValidator:
    return DefaultPartitionPlanOverrideValidator(
        rules=[DefaultPartitionPlanOverrideRequiredColumnRule(message="default partition plan override needs an entry"), DefaultPartitionPlanOverrideAllowedCodeRule(allowed=["strict", "weighted", "global"]), DefaultPartitionPlanOverrideCodeLengthRule(max_length=86400)],
    )


class DefaultPartitionPlanOverrideStore(Protocol):
    """Keeps default partition plan overrides by code."""

    def find(self, code: str) -> DefaultPartitionPlanOverride | None: ...

    def save(self, item: DefaultPartitionPlanOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultPartitionPlanOverride]: ...


@dataclass
class MemoryDefaultPartitionPlanOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultPartitionPlanOverride]
    order: list[str]

    def find(self, code: str) -> DefaultPartitionPlanOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultPartitionPlanOverride) -> None:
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

    def list(self) -> list[DefaultPartitionPlanOverride]:
        out: list[DefaultPartitionPlanOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_partition_plan_override_store() -> DefaultPartitionPlanOverrideStore:
    return MemoryDefaultPartitionPlanOverrideStore(items={}, order=[])


@dataclass
class CachedDefaultPartitionPlanOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultPartitionPlanOverrideStore
    entries: dict[str, DefaultPartitionPlanOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultPartitionPlanOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultPartitionPlanOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultPartitionPlanOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultPartitionPlanOverride]:
        return self.inner.list()


def new_cached_default_partition_plan_override_store(
    inner: MemoryDefaultPartitionPlanOverrideStore,
    ttl: int,
    clock: Clock,
) -> DefaultPartitionPlanOverrideStore:
    return CachedDefaultPartitionPlanOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultPartitionPlanOverrideQuery:
    """Selects default partition plan overrides. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultPartitionPlanOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultPartitionPlanOverride]) -> list[DefaultPartitionPlanOverride]:
        matched: list[DefaultPartitionPlanOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_partition_plan_overrides(
    store: DefaultPartitionPlanOverrideStore,
    query: DefaultPartitionPlanOverrideQuery,
) -> list[DefaultPartitionPlanOverride]:
    return query.apply(store.list())


class DefaultPartitionPlanOverrideModifier(Protocol):
    """One step of the default partition plan override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultPartitionPlanOverride, value: float) -> float: ...


@dataclass
class CapDefaultPartitionPlanOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultPartitionPlanOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDefaultPartitionPlanOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultPartitionPlanOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultPartitionPlanOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultPartitionPlanOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultPartitionPlanOverrideEngine:
    """Runs the default partition plan override steps in order and keeps a trace of each."""

    steps: list[DefaultPartitionPlanOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultPartitionPlanOverride) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[DefaultPartitionPlanOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_partition_plan_override_engine(flags: Registry) -> DefaultPartitionPlanOverrideEngine:
    return DefaultPartitionPlanOverrideEngine(
        steps=[CapDefaultPartitionPlanOverrideAdjuster(cap=14332.0), FlaggedDefaultPartitionPlanOverrideAdjuster(flags=flags, flag="default-partition-plan-override-rolling", percent=1.3), MinimumDefaultPartitionPlanOverrideAdjuster(minimum=31.3)],
        trace=[],
        floor=3.7,
        ceiling=36646.4,
    )


@dataclass
class DefaultPartitionPlanOverrideView:
    """How screens and exports show a default partition plan override."""

    code: str
    name: str
    column: str
    bytes_scanned_text: str
    schema_version: str
    status_label: str


def to_default_partition_plan_override_view(item: DefaultPartitionPlanOverride) -> DefaultPartitionPlanOverrideView:
    return DefaultPartitionPlanOverrideView(
        code=truncate(item.code, 40),
        name=item.name,
        column=truncate(item.column, 80),
        bytes_scanned_text=str(item.bytes_scanned),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_default_partition_plan_override_views(
    items: list[DefaultPartitionPlanOverride],
) -> list[DefaultPartitionPlanOverrideView]:
    views: list[DefaultPartitionPlanOverrideView] = []
    for item in items:
        views.append(to_default_partition_plan_override_view(item))
    return views


def sum_default_partition_plan_override_view(view: DefaultPartitionPlanOverrideView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_bytes_scanned) + float(parsed_schema_version)


@dataclass
class DefaultPartitionPlanOverrideWorkflow:
    """Moves default partition plan overrides through their life cycle and keeps a journal of what it did."""

    store: DefaultPartitionPlanOverrideStore
    validator: DefaultPartitionPlanOverrideValidator
    clock: Clock
    journal: list[str]
    engine: DefaultPartitionPlanOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default partition plan override {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultPartitionPlanOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default partition plan override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultPartitionPlanOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default partition plan override {code} not found")
        result = self.engine.evaluate(item)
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


def new_default_partition_plan_override_workflow(
    store: DefaultPartitionPlanOverrideStore,
    clock: Clock,
    flags: Registry,
) -> DefaultPartitionPlanOverrideWorkflow:
    return DefaultPartitionPlanOverrideWorkflow(
        store=store,
        validator=default_default_partition_plan_override_validator(),
        clock=clock,
        journal=[],
        engine=default_default_partition_plan_override_engine(flags),
    )


def normalize_default_partition_plan_override_code(code: str) -> str:
    """Puts a default partition plan override code in its canonical DPPO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DPPO-"):
        return clean
    return f"DPPO-{clean.replace(' ', '-')}"


def probe_default_partition_plan_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-partition-plan-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_schema_digests_for_override(items: list[RollingSchemaDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_default_partition_plan_overrides_from_digest(
    items: list[RollingSchemaDigest],
) -> list[DefaultPartitionPlanOverride]:
    out: list[DefaultPartitionPlanOverride] = []
    for item in items:
        derived = new_default_partition_plan_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_default_partition_plan_override(item: DefaultPartitionPlanOverride) -> str:
    return rolling_schema_digest_bucket(item.net_total())
