"""Manual analysis audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualAnalysisAuditStatus(StrEnum):
    """Where a manual analysis audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ManualAnalysisAudit:
    """A manual analysis audit. Its code is unique within a tenant."""

    code: str
    label: str
    country: str
    amount: float
    watermark: int
    cost: float
    contact_email: str
    null_ratio: float
    notes: str
    status: ManualAnalysisAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAnalysisAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ManualAnalysisAuditStatus) -> bool:
        match self.status:
            case ManualAnalysisAuditStatus.CREATED:
                return next_ == ManualAnalysisAuditStatus.VALIDATED
            case ManualAnalysisAuditStatus.VALIDATED:
                match next_:
                    case ManualAnalysisAuditStatus.PUBLISHED:
                        return True
                return False
            case ManualAnalysisAuditStatus.PUBLISHED:
                match next_:
                    case ManualAnalysisAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualAnalysisAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual analysis audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(float(self.watermark) + self.amount, 2)

    def copy(self) -> ManualAnalysisAudit:
        return ManualAnalysisAudit(
            code=self.code,
            label=self.label,
            country=self.country,
            amount=self.amount,
            watermark=self.watermark,
            cost=self.cost,
            contact_email=self.contact_email,
            null_ratio=self.null_ratio,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_manual_analysis_audit(code: str, label: str) -> ManualAnalysisAudit:
    """Starts a manual analysis audit in status created."""
    return ManualAnalysisAudit(
        code=code,
        label=label,
        country="",
        amount=0.0,
        watermark=0,
        cost=0.0,
        contact_email="",
        null_ratio=0.0,
        notes="",
        status=ManualAnalysisAuditStatus.CREATED,
    )


class ManualAnalysisAuditRule(Protocol):
    """A rule a manual analysis audit must pass. Check returns its problems, or none."""

    def check(self, item: ManualAnalysisAudit) -> list[str]: ...


@dataclass
class ManualAnalysisAuditCodePrefixRule:
    prefix: str

    def check(self, item: ManualAnalysisAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualAnalysisAuditCostRangeRule:
    min: float
    max: float

    def check(self, item: ManualAnalysisAudit) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ManualAnalysisAuditCodeLengthRule:
    max_length: int

    def check(self, item: ManualAnalysisAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAnalysisAuditNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ManualAnalysisAudit) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ManualAnalysisAuditValidator:
    """Runs every rule of a manual analysis audit."""

    rules: list[ManualAnalysisAuditRule]

    def validate(self, item: ManualAnalysisAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualAnalysisAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAnalysisAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_analysis_audit_validator() -> ManualAnalysisAuditValidator:
    return ManualAnalysisAuditValidator(
        rules=[ManualAnalysisAuditCodePrefixRule(prefix="Q"), ManualAnalysisAuditCostRangeRule(min=9.3, max=4787.8), ManualAnalysisAuditCodeLengthRule(max_length=64), ManualAnalysisAuditNullRatioRangeRule(min=3.8, max=971.7)],
    )


class ManualAnalysisAuditStore(Protocol):
    """Keeps manual analysis audits by code."""

    def find(self, code: str) -> ManualAnalysisAudit | None: ...

    def save(self, item: ManualAnalysisAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAnalysisAudit]: ...


@dataclass
class MemoryManualAnalysisAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAnalysisAudit]
    order: list[str]

    def find(self, code: str) -> ManualAnalysisAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAnalysisAudit) -> None:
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

    def list(self) -> list[ManualAnalysisAudit]:
        out: list[ManualAnalysisAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_analysis_audit_store() -> ManualAnalysisAuditStore:
    return MemoryManualAnalysisAuditStore(items={}, order=[])


@dataclass
class CachedManualAnalysisAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAnalysisAuditStore
    entries: dict[str, ManualAnalysisAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAnalysisAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAnalysisAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAnalysisAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAnalysisAudit]:
        return self.inner.list()


def new_cached_manual_analysis_audit_store(
    inner: MemoryManualAnalysisAuditStore,
    ttl: int,
    clock: Clock,
) -> ManualAnalysisAuditStore:
    return CachedManualAnalysisAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAnalysisAuditQuery:
    """Selects manual analysis audits. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAnalysisAudit) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAnalysisAudit]) -> list[ManualAnalysisAudit]:
        matched: list[ManualAnalysisAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_analysis_audits(
    store: ManualAnalysisAuditStore,
    query: ManualAnalysisAuditQuery,
) -> list[ManualAnalysisAudit]:
    return query.apply(store.list())


class ManualAnalysisAuditAdjuster(Protocol):
    """One step of the manual analysis audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAnalysisAudit, value: float) -> float: ...


@dataclass
class RoundingManualAnalysisAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualAnalysisAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualAnalysisAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualAnalysisAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedManualAnalysisAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualAnalysisAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualAnalysisAuditNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: ManualAnalysisAudit, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class CapManualAnalysisAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualAnalysisAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualAnalysisAuditEngine:
    """Runs the manual analysis audit steps in order and keeps a trace of each."""

    steps: list[ManualAnalysisAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualAnalysisAudit) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualAnalysisAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_analysis_audit_engine(flags: Registry) -> ManualAnalysisAuditEngine:
    return ManualAnalysisAuditEngine(
        steps=[RoundingManualAnalysisAuditAdjuster(step=0.1), MinimumManualAnalysisAuditAdjuster(minimum=49.1), FlaggedManualAnalysisAuditAdjuster(flags=flags, flag="manual-analysis-audit-pending", percent=-8.6), ManualAnalysisAuditNullRatioOffsetAdjuster(weight=0.55), CapManualAnalysisAuditAdjuster(cap=32167.0)],
        trace=[],
        floor=1.0,
        ceiling=37697.2,
    )


@dataclass
class ManualAnalysisAuditView:
    """How screens and exports show a manual analysis audit."""

    code: str
    label: str
    country: str
    amount: str
    watermark_text: str
    cost: str
    contact_email: str
    null_ratio: str
    notes_text: str
    status_label: str


def to_manual_analysis_audit_view(item: ManualAnalysisAudit) -> ManualAnalysisAuditView:
    return ManualAnalysisAuditView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 40),
        country=item.country,
        amount=format(item.amount, ".2f"),
        watermark_text=str(item.watermark),
        cost=format(item.cost, ".2f"),
        contact_email=item.contact_email,
        null_ratio=format(item.null_ratio, ".2f"),
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_manual_analysis_audit_views(items: list[ManualAnalysisAudit]) -> list[ManualAnalysisAuditView]:
    views: list[ManualAnalysisAuditView] = []
    for item in items:
        views.append(to_manual_analysis_audit_view(item))
    return views


def sum_manual_analysis_audit_view(view: ManualAnalysisAuditView) -> float:
    parsed_amount = float(view.amount)
    parsed_watermark = int(view.watermark_text)
    parsed_cost = float(view.cost)
    return parsed_amount + float(parsed_watermark) + parsed_cost


@dataclass
class ManualAnalysisAuditWorkflow:
    """Moves manual analysis audits through their life cycle and keeps a journal of what it did."""

    store: ManualAnalysisAuditStore
    validator: ManualAnalysisAuditValidator
    clock: Clock
    journal: list[str]
    engine: ManualAnalysisAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAnalysisAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAnalysisAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis audit {code} not found")
        result = self.engine.compute(item)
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


def new_manual_analysis_audit_workflow(
    store: ManualAnalysisAuditStore,
    clock: Clock,
    flags: Registry,
) -> ManualAnalysisAuditWorkflow:
    return ManualAnalysisAuditWorkflow(
        store=store,
        validator=default_manual_analysis_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_analysis_audit_engine(flags),
    )


def manual_analysis_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_analysis_audit_code(code: str) -> str:
    """Puts a manual analysis audit code in its canonical MAA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MAA-"):
        return clean
    return f"MAA-{clean.replace(' ', '-')}"


def merge_manual_analysis_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_analysis_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-analysis-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
