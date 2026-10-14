"""Primary training run audits: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryTrainingRunAuditStatus(StrEnum):
    """Where a primary training run audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryTrainingRunAudit:
    """A primary training run audit as the training run team keeps it."""

    code: str
    name: str
    owner_team: str
    discount: float
    capacity: int
    dataset_id: str
    updated_at: int
    contact_email: str
    maximum: float
    expires_at: int
    created_at: int
    status: PrimaryTrainingRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryTrainingRunAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryTrainingRunAuditStatus) -> bool:
        match self.status:
            case PrimaryTrainingRunAuditStatus.DRAFT:
                return next_ == PrimaryTrainingRunAuditStatus.SUSPENDED
            case PrimaryTrainingRunAuditStatus.PENDING:
                match next_:
                    case PrimaryTrainingRunAuditStatus.ACTIVE | PrimaryTrainingRunAuditStatus.SUSPENDED:
                        return True
                return False
            case PrimaryTrainingRunAuditStatus.ACTIVE:
                return next_ == PrimaryTrainingRunAuditStatus.CLOSED
            case PrimaryTrainingRunAuditStatus.SUSPENDED:
                return next_ == PrimaryTrainingRunAuditStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryTrainingRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary training run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(float(self.updated_at) * float(self.created_at), 2)

    def copy(self) -> PrimaryTrainingRunAudit:
        return PrimaryTrainingRunAudit(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            discount=self.discount,
            capacity=self.capacity,
            dataset_id=self.dataset_id,
            updated_at=self.updated_at,
            contact_email=self.contact_email,
            maximum=self.maximum,
            expires_at=self.expires_at,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_training_run_audit(code: str, name: str) -> PrimaryTrainingRunAudit:
    """Starts a primary training run audit in status draft."""
    return PrimaryTrainingRunAudit(
        code=code,
        name=name,
        owner_team="",
        discount=0.0,
        capacity=0,
        dataset_id="",
        updated_at=0,
        contact_email="",
        maximum=0.0,
        expires_at=0,
        created_at=0,
        status=PrimaryTrainingRunAuditStatus.DRAFT,
    )


class PrimaryTrainingRunAuditRule(Protocol):
    """A rule a primary training run audit must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryTrainingRunAudit) -> list[str]: ...


@dataclass
class PrimaryTrainingRunAuditRequiredOwnerTeamRule:
    message: str

    def check(self, item: PrimaryTrainingRunAudit) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunAuditRequiredDatasetIdRule:
    message: str

    def check(self, item: PrimaryTrainingRunAudit) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunAuditRequiredCodeRule:
    message: str

    def check(self, item: PrimaryTrainingRunAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryTrainingRunAuditDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryTrainingRunAudit) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class PrimaryTrainingRunAuditNameLengthRule:
    max_length: int

    def check(self, item: PrimaryTrainingRunAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryTrainingRunAuditValidator:
    """Runs every rule of a primary training run audit."""

    rules: list[PrimaryTrainingRunAuditRule]

    def validate(self, item: PrimaryTrainingRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryTrainingRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryTrainingRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_training_run_audit_validator() -> PrimaryTrainingRunAuditValidator:
    return PrimaryTrainingRunAuditValidator(
        rules=[PrimaryTrainingRunAuditRequiredOwnerTeamRule(message="primary training run audit needs an entry"), PrimaryTrainingRunAuditRequiredDatasetIdRule(message="primary training run audit needs an entry"), PrimaryTrainingRunAuditRequiredCodeRule(message="primary training run audit needs an entry"), PrimaryTrainingRunAuditDiscountRangeRule(min=4.1, max=2363.5), PrimaryTrainingRunAuditNameLengthRule(max_length=86400)],
    )


class PrimaryTrainingRunAuditStore(Protocol):
    """Keeps primary training run audits by code."""

    def find(self, code: str) -> PrimaryTrainingRunAudit | None: ...

    def save(self, item: PrimaryTrainingRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryTrainingRunAudit]: ...


@dataclass
class MemoryPrimaryTrainingRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryTrainingRunAudit]
    order: list[str]

    def find(self, code: str) -> PrimaryTrainingRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryTrainingRunAudit) -> None:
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

    def list(self) -> list[PrimaryTrainingRunAudit]:
        out: list[PrimaryTrainingRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_training_run_audit_store() -> PrimaryTrainingRunAuditStore:
    return MemoryPrimaryTrainingRunAuditStore(items={}, order=[])


@dataclass
class CachedPrimaryTrainingRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryTrainingRunAuditStore
    entries: dict[str, PrimaryTrainingRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryTrainingRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryTrainingRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryTrainingRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryTrainingRunAudit]:
        return self.inner.list()


def new_cached_primary_training_run_audit_store(
    inner: MemoryPrimaryTrainingRunAuditStore,
    ttl: int,
    clock: Clock,
) -> PrimaryTrainingRunAuditStore:
    return CachedPrimaryTrainingRunAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryTrainingRunAuditQuery:
    """Selects primary training run audits. Empty fields match all."""

    owner_team: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryTrainingRunAudit) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryTrainingRunAudit]) -> list[PrimaryTrainingRunAudit]:
        matched: list[PrimaryTrainingRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_training_run_audits(
    store: PrimaryTrainingRunAuditStore,
    query: PrimaryTrainingRunAuditQuery,
) -> list[PrimaryTrainingRunAudit]:
    return query.apply(store.list())


class PrimaryTrainingRunAuditStep(Protocol):
    """One step of the primary training run audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryTrainingRunAudit, value: float) -> float: ...


@dataclass
class CapPrimaryTrainingRunAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryTrainingRunAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryTrainingRunAuditMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: PrimaryTrainingRunAudit, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TieredPrimaryTrainingRunAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryTrainingRunAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryTrainingRunAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryTrainingRunAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPrimaryTrainingRunAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryTrainingRunAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamPrimaryTrainingRunAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PrimaryTrainingRunAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryTrainingRunAuditEngine:
    """Runs the primary training run audit steps in order and keeps a trace of each."""

    steps: list[PrimaryTrainingRunAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryTrainingRunAudit) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[PrimaryTrainingRunAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_training_run_audit_engine(flags: Registry) -> PrimaryTrainingRunAuditEngine:
    return PrimaryTrainingRunAuditEngine(
        steps=[CapPrimaryTrainingRunAuditAdjuster(cap=47286.0), PrimaryTrainingRunAuditMaximumOffsetAdjuster(weight=0.67), TieredPrimaryTrainingRunAuditAdjuster(bounds=[1748.0, 1926.0, 7568.0], rates=[0.85, 1.19, 0.81]), RoundingPrimaryTrainingRunAuditAdjuster(step=0.05), FlaggedPrimaryTrainingRunAuditAdjuster(flags=flags, flag="primary-training-run-audit-primary", percent=-7.6), OwnerTeamPrimaryTrainingRunAuditAdjuster(factors={"central": 1.08})],
        trace=[],
        floor=3.2,
        ceiling=13428.0,
    )


@dataclass
class PrimaryTrainingRunAuditView:
    """How screens and exports show a primary training run audit."""

    code_text: str
    name: str
    owner_team: str
    discount: str
    capacity: str
    dataset_id: str
    updated_at: str
    contact_email: str
    maximum: str
    expires_at: str
    created_at: str
    status_label: str


def to_primary_training_run_audit_view(item: PrimaryTrainingRunAudit) -> PrimaryTrainingRunAuditView:
    return PrimaryTrainingRunAuditView(
        code_text=truncate(item.code, 64),
        name=item.name,
        owner_team=truncate(item.owner_team, 40),
        discount=format(item.discount, ".2f"),
        capacity=str(item.capacity),
        dataset_id=item.dataset_id,
        updated_at=str(item.updated_at),
        contact_email=item.contact_email,
        maximum=format(item.maximum, ".2f"),
        expires_at=str(item.expires_at),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_primary_training_run_audit_views(items: list[PrimaryTrainingRunAudit]) -> list[PrimaryTrainingRunAuditView]:
    views: list[PrimaryTrainingRunAuditView] = []
    for item in items:
        views.append(to_primary_training_run_audit_view(item))
    return views


def sum_primary_training_run_audit_view(view: PrimaryTrainingRunAuditView) -> float:
    parsed_discount = float(view.discount)
    parsed_capacity = int(view.capacity)
    parsed_updated_at = int(view.updated_at)
    return parsed_discount + float(parsed_capacity) + float(parsed_updated_at)


@dataclass
class PrimaryTrainingRunAuditReport:
    """Totals of primary training run audits by owner team."""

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


def build_primary_training_run_audit_report(
    title: str,
    items: list[PrimaryTrainingRunAudit],
    clock: Clock,
) -> PrimaryTrainingRunAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryTrainingRunAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryTrainingRunAuditService:
    """Moves primary training run audits through their life cycle and keeps a journal of what it did."""

    store: PrimaryTrainingRunAuditStore
    validator: PrimaryTrainingRunAuditValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryTrainingRunAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryTrainingRunAuditStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryTrainingRunAuditStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary training run audit {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_training_run_audit_service(
    store: PrimaryTrainingRunAuditStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryTrainingRunAuditService:
    return PrimaryTrainingRunAuditService(
        store=store,
        validator=default_primary_training_run_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_training_run_audit_engine(flags),
    )


def primary_training_run_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_training_run_audit(score: float) -> str:
    """Names the band a primary training run audit score falls in."""
    if score < 67.2:
        return "low"
    if score < 69.8:
        return "watch"
    if score < 89.1:
        return "critical"
    return "elevated"


def normalize_primary_training_run_audit_code(code: str) -> str:
    """Puts a primary training run audit code in its canonical PTRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PTRA-"):
        return clean
    return f"PTRA-{clean.replace(' ', '-')}"


def merge_primary_training_run_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
