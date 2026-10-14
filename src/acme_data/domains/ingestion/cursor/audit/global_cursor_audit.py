"""Global cursor audits: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalCursorAuditStatus(StrEnum):
    """Where a global cursor audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalCursorAudit:
    """A global cursor audit as the cursor team keeps it."""

    code: str
    label: str
    category: str
    maximum: float
    budget: float
    bytes_scanned: int
    visible: bool
    schema_version: int
    status: GlobalCursorAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCursorAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalCursorAuditStatus) -> bool:
        match self.status:
            case GlobalCursorAuditStatus.PLANNED:
                match next_:
                    case GlobalCursorAuditStatus.SCHEDULED:
                        return True
                return False
            case GlobalCursorAuditStatus.SCHEDULED:
                return next_ == GlobalCursorAuditStatus.IN_PROGRESS or next_ == GlobalCursorAuditStatus.COMPLETED
            case GlobalCursorAuditStatus.IN_PROGRESS:
                match next_:
                    case GlobalCursorAuditStatus.COMPLETED | GlobalCursorAuditStatus.CANCELLED:
                        return True
                return False
            case GlobalCursorAuditStatus.COMPLETED:
                match next_:
                    case GlobalCursorAuditStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCursorAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cursor audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(self.budget * self.maximum, 2)

    def copy(self) -> GlobalCursorAudit:
        return GlobalCursorAudit(
            code=self.code,
            label=self.label,
            category=self.category,
            maximum=self.maximum,
            budget=self.budget,
            bytes_scanned=self.bytes_scanned,
            visible=self.visible,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_cursor_audit(code: str, label: str) -> GlobalCursorAudit:
    """Starts a global cursor audit in status planned."""
    return GlobalCursorAudit(
        code=code,
        label=label,
        category="",
        maximum=0.0,
        budget=0.0,
        bytes_scanned=0,
        visible=False,
        schema_version=0,
        status=GlobalCursorAuditStatus.PLANNED,
    )


class GlobalCursorAuditRule(Protocol):
    """A rule a global cursor audit must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCursorAudit) -> list[str]: ...


@dataclass
class GlobalCursorAuditRequiredCodeRule:
    message: str

    def check(self, item: GlobalCursorAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCursorAuditAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalCursorAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class GlobalCursorAuditBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCursorAudit) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCursorAuditCategoryLengthRule:
    max_length: int

    def check(self, item: GlobalCursorAudit) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCursorAuditSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalCursorAudit) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCursorAuditCodePrefixRule:
    prefix: str

    def check(self, item: GlobalCursorAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalCursorAuditValidator:
    """Runs every rule of a global cursor audit."""

    rules: list[GlobalCursorAuditRule]

    def validate(self, item: GlobalCursorAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCursorAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCursorAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cursor_audit_validator() -> GlobalCursorAuditValidator:
    return GlobalCursorAuditValidator(
        rules=[GlobalCursorAuditRequiredCodeRule(message="global cursor audit needs an entry"), GlobalCursorAuditAllowedCodeRule(allowed=["pending", "weighted"]), GlobalCursorAuditBytesScannedRangeRule(min=32, max=255), GlobalCursorAuditCategoryLengthRule(max_length=16), GlobalCursorAuditSchemaVersionRangeRule(min=64, max=86400), GlobalCursorAuditCodePrefixRule(prefix="OPS")],
    )


class GlobalCursorAuditStore(Protocol):
    """Keeps global cursor audits by code."""

    def find(self, code: str) -> GlobalCursorAudit | None: ...

    def save(self, item: GlobalCursorAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCursorAudit]: ...


@dataclass
class MemoryGlobalCursorAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCursorAudit]
    order: list[str]

    def find(self, code: str) -> GlobalCursorAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCursorAudit) -> None:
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

    def list(self) -> list[GlobalCursorAudit]:
        out: list[GlobalCursorAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_cursor_audit_store() -> GlobalCursorAuditStore:
    return MemoryGlobalCursorAuditStore(items={}, order=[])


@dataclass
class CachedGlobalCursorAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCursorAuditStore
    entries: dict[str, GlobalCursorAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCursorAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCursorAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCursorAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCursorAudit]:
        return self.inner.list()


def new_cached_global_cursor_audit_store(
    inner: MemoryGlobalCursorAuditStore,
    ttl: int,
    clock: Clock,
) -> GlobalCursorAuditStore:
    return CachedGlobalCursorAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlobalCursorAuditQuery:
    """Selects global cursor audits. Empty fields match all."""

    category: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCursorAudit) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCursorAudit]) -> list[GlobalCursorAudit]:
        matched: list[GlobalCursorAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_cursor_audits(
    store: GlobalCursorAuditStore,
    query: GlobalCursorAuditQuery,
) -> list[GlobalCursorAudit]:
    return query.apply(store.list())


class GlobalCursorAuditAdjuster(Protocol):
    """One step of the global cursor audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCursorAudit, value: float) -> float: ...


@dataclass
class CapGlobalCursorAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCursorAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalCursorAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCursorAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalCursorAuditBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: GlobalCursorAudit, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredGlobalCursorAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCursorAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalCursorAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalCursorAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryGlobalCursorAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: GlobalCursorAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalCursorAuditEngine:
    """Runs the global cursor audit steps in order and keeps a trace of each."""

    steps: list[GlobalCursorAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalCursorAudit) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalCursorAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_cursor_audit_engine(flags: Registry) -> GlobalCursorAuditEngine:
    return GlobalCursorAuditEngine(
        steps=[CapGlobalCursorAuditAdjuster(cap=15253.0), FlaggedGlobalCursorAuditAdjuster(flags=flags, flag="global-cursor-audit-tiered", percent=-9.6), GlobalCursorAuditBytesScannedOffsetAdjuster(weight=1.75), TieredGlobalCursorAuditAdjuster(bounds=[4373.0, 5728.0, 8690.0, 9568.0], rates=[0.97, 1.11, 1.16, 0.82]), MinimumGlobalCursorAuditAdjuster(minimum=34.0), CategoryGlobalCursorAuditAdjuster(factors={"retail": 0.83})],
        trace=[],
        floor=4.8,
        ceiling=24691.8,
    )


@dataclass
class GlobalCursorAuditReport:
    """Totals of global cursor audits by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_global_cursor_audit_report(
    title: str,
    items: list[GlobalCursorAudit],
    clock: Clock,
) -> GlobalCursorAuditReport:
    groups: dict[str, list[GlobalCursorAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalCursorAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return GlobalCursorAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalCursorAuditManager:
    """Moves global cursor audits through their life cycle and keeps a journal of what it did."""

    store: GlobalCursorAuditStore
    validator: GlobalCursorAuditValidator
    clock: Clock
    journal: list[str]
    engine: GlobalCursorAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCursorAuditStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCursorAuditStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor audit {code} not found")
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


def new_global_cursor_audit_manager(
    store: GlobalCursorAuditStore,
    clock: Clock,
    flags: Registry,
) -> GlobalCursorAuditManager:
    return GlobalCursorAuditManager(
        store=store,
        validator=default_global_cursor_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_global_cursor_audit_engine(flags),
    )


def probe_global_cursor_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-cursor-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_cursor_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34986.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34986.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_global_cursor_audit_code(code: str) -> str:
    """Puts a global cursor audit code in its canonical GCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCA-"):
        return clean
    return f"GCA-{clean.replace(' ', '-')}"
