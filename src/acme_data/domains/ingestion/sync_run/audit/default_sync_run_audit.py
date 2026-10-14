"""Default sync run audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultSyncRunAuditStatus(StrEnum):
    """Where a default sync run audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultSyncRunAudit:
    """The record of a default sync run audit and its current status."""

    code: str
    title: str
    owner_team: str
    phone: str
    window_days: int
    attributes: dict[str, str]
    attempts: int
    drift: float
    ends_at: int
    quantity: int
    status: DefaultSyncRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSyncRunAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultSyncRunAuditStatus) -> bool:
        match self.status:
            case DefaultSyncRunAuditStatus.CREATED:
                match next_:
                    case DefaultSyncRunAuditStatus.VALIDATED:
                        return True
                return False
            case DefaultSyncRunAuditStatus.VALIDATED:
                return next_ == DefaultSyncRunAuditStatus.PUBLISHED
            case DefaultSyncRunAuditStatus.PUBLISHED:
                match next_:
                    case DefaultSyncRunAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultSyncRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default sync run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(float(self.attempts) + self.drift, 2)

    def copy(self) -> DefaultSyncRunAudit:
        return DefaultSyncRunAudit(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            phone=self.phone,
            window_days=self.window_days,
            attributes=self.attributes,
            attempts=self.attempts,
            drift=self.drift,
            ends_at=self.ends_at,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_sync_run_audit(code: str, title: str) -> DefaultSyncRunAudit:
    """Starts a default sync run audit in status created."""
    return DefaultSyncRunAudit(
        code=code,
        title=title,
        owner_team="",
        phone="",
        window_days=0,
        attributes={},
        attempts=0,
        drift=0.0,
        ends_at=0,
        quantity=0,
        status=DefaultSyncRunAuditStatus.CREATED,
    )


class DefaultSyncRunAuditRule(Protocol):
    """A rule a default sync run audit must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSyncRunAudit) -> list[str]: ...


@dataclass
class DefaultSyncRunAuditAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: DefaultSyncRunAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is unknown"]
        return []


@dataclass
class DefaultSyncRunAuditEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSyncRunAudit) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSyncRunAuditAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSyncRunAudit) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class DefaultSyncRunAuditRequiredCodeRule:
    message: str

    def check(self, item: DefaultSyncRunAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSyncRunAuditValidator:
    """Runs every rule of a default sync run audit."""

    rules: list[DefaultSyncRunAuditRule]

    def validate(self, item: DefaultSyncRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSyncRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSyncRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_sync_run_audit_validator() -> DefaultSyncRunAuditValidator:
    return DefaultSyncRunAuditValidator(
        rules=[DefaultSyncRunAuditAllowedOwnerTeamRule(allowed=["lenient", "default", "rolling"]), DefaultSyncRunAuditEndsAtRangeRule(min=80, max=3600), DefaultSyncRunAuditAttemptsRangeRule(min=80, max=255), DefaultSyncRunAuditRequiredCodeRule(message="default sync run audit needs an entry")],
    )


class DefaultSyncRunAuditStore(Protocol):
    """Keeps default sync run audits by code."""

    def find(self, code: str) -> DefaultSyncRunAudit | None: ...

    def save(self, item: DefaultSyncRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSyncRunAudit]: ...


@dataclass
class MemoryDefaultSyncRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSyncRunAudit]
    order: list[str]

    def find(self, code: str) -> DefaultSyncRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSyncRunAudit) -> None:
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

    def list(self) -> list[DefaultSyncRunAudit]:
        out: list[DefaultSyncRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_sync_run_audit_store() -> DefaultSyncRunAuditStore:
    return MemoryDefaultSyncRunAuditStore(items={}, order=[])


@dataclass
class CachedDefaultSyncRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSyncRunAuditStore
    entries: dict[str, DefaultSyncRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSyncRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSyncRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSyncRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSyncRunAudit]:
        return self.inner.list()


def new_cached_default_sync_run_audit_store(
    inner: MemoryDefaultSyncRunAuditStore,
    ttl: int,
    clock: Clock,
) -> DefaultSyncRunAuditStore:
    return CachedDefaultSyncRunAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSyncRunAuditQuery:
    """Selects default sync run audits. Empty fields match all."""

    owner_team: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSyncRunAudit) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSyncRunAudit]) -> list[DefaultSyncRunAudit]:
        matched: list[DefaultSyncRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_sync_run_audits(
    store: DefaultSyncRunAuditStore,
    query: DefaultSyncRunAuditQuery,
) -> list[DefaultSyncRunAudit]:
    return query.apply(store.list())


class DefaultSyncRunAuditModifier(Protocol):
    """One step of the default sync run audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSyncRunAudit, value: float) -> float: ...


@dataclass
class FlaggedDefaultSyncRunAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultSyncRunAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultSyncRunAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultSyncRunAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultSyncRunAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultSyncRunAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultSyncRunAuditEngine:
    """Runs the default sync run audit steps in order and keeps a trace of each."""

    steps: list[DefaultSyncRunAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultSyncRunAudit) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[DefaultSyncRunAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_sync_run_audit_engine(flags: Registry) -> DefaultSyncRunAuditEngine:
    return DefaultSyncRunAuditEngine(
        steps=[FlaggedDefaultSyncRunAuditAdjuster(flags=flags, flag="default-sync-run-audit-default", percent=-1.6), TieredDefaultSyncRunAuditAdjuster(bounds=[3251.0, 6924.0, 8183.0], rates=[1.2, 0.91, 1.19]), CapDefaultSyncRunAuditAdjuster(cap=14801.0)],
        trace=[],
        floor=4.2,
        ceiling=42574.3,
    )


@dataclass
class DefaultSyncRunAuditView:
    """How screens and exports show a default sync run audit."""

    code_text: str
    title: str
    owner_team: str
    phone_text: str
    window_days: str
    attempts: str
    drift: str
    ends_at: str
    quantity: str
    status_label: str


def to_default_sync_run_audit_view(item: DefaultSyncRunAudit) -> DefaultSyncRunAuditView:
    return DefaultSyncRunAuditView(
        code_text=truncate(item.code, 40),
        title=item.title,
        owner_team=item.owner_team,
        phone_text=item.phone,
        window_days=str(item.window_days),
        attempts=str(item.attempts),
        drift=format(item.drift, ".2f"),
        ends_at=str(item.ends_at),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_default_sync_run_audit_views(items: list[DefaultSyncRunAudit]) -> list[DefaultSyncRunAuditView]:
    views: list[DefaultSyncRunAuditView] = []
    for item in items:
        views.append(to_default_sync_run_audit_view(item))
    return views


def sum_default_sync_run_audit_view(view: DefaultSyncRunAuditView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_attempts = int(view.attempts)
    parsed_drift = float(view.drift)
    return float(parsed_window_days) + float(parsed_attempts) + parsed_drift


@dataclass
class DefaultSyncRunAuditWorkflow:
    """Moves default sync run audits through their life cycle and keeps a journal of what it did."""

    store: DefaultSyncRunAuditStore
    validator: DefaultSyncRunAuditValidator
    clock: Clock
    journal: list[str]
    engine: DefaultSyncRunAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default sync run audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSyncRunAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default sync run audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSyncRunAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default sync run audit {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_default_sync_run_audit_workflow(
    store: DefaultSyncRunAuditStore,
    clock: Clock,
    flags: Registry,
) -> DefaultSyncRunAuditWorkflow:
    return DefaultSyncRunAuditWorkflow(
        store=store,
        validator=default_default_sync_run_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_default_sync_run_audit_engine(flags),
    )


def default_sync_run_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64115.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64115.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_default_sync_run_audit_code(code: str) -> str:
    """Puts a default sync run audit code in its canonical DSRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSRA-"):
        return clean
    return f"DSRA-{clean.replace(' ', '-')}"


def default_sync_run_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_default_sync_run_audit(score: float) -> str:
    """Names the band a default sync run audit score falls in."""
    if score < 43.6:
        return "ok"
    if score < 54.6:
        return "watch"
    return "minimal"
