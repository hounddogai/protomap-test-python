"""Glossary term audits: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class GlossaryTermAuditStatus(StrEnum):
    """Where a glossary term audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlossaryTermAudit:
    """One glossary term audit, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    unit: str
    score: float
    budget: float
    cost: float
    maximum: float
    rate: float
    status: GlossaryTermAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermAuditStatus) -> bool:
        match self.status:
            case GlossaryTermAuditStatus.IDLE:
                match next_:
                    case GlossaryTermAuditStatus.STOPPED:
                        return True
                return False
            case GlossaryTermAuditStatus.WARMING:
                match next_:
                    case GlossaryTermAuditStatus.READY:
                        return True
                return False
            case GlossaryTermAuditStatus.READY:
                match next_:
                    case GlossaryTermAuditStatus.DRAINING | GlossaryTermAuditStatus.STOPPED:
                        return True
                return False
            case GlossaryTermAuditStatus.DRAINING:
                match next_:
                    case GlossaryTermAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(self.score - self.rate, 2)

    def copy(self) -> GlossaryTermAudit:
        return GlossaryTermAudit(
            code=self.code,
            label=self.label,
            phone=self.phone,
            unit=self.unit,
            score=self.score,
            budget=self.budget,
            cost=self.cost,
            maximum=self.maximum,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_glossary_term_audit(code: str, label: str) -> GlossaryTermAudit:
    """Starts a glossary term audit in status idle."""
    return GlossaryTermAudit(
        code=code,
        label=label,
        phone="",
        unit="",
        score=0.0,
        budget=0.0,
        cost=0.0,
        maximum=0.0,
        rate=0.0,
        status=GlossaryTermAuditStatus.IDLE,
    )


class GlossaryTermAuditRule(Protocol):
    """A rule a glossary term audit must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermAudit) -> list[str]: ...


@dataclass
class GlossaryTermAuditCostRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermAudit) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermAuditUnitLengthRule:
    max_length: int

    def check(self, item: GlossaryTermAudit) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermAuditCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermAuditValidator:
    """Runs every rule of a glossary term audit."""

    rules: list[GlossaryTermAuditRule]

    def validate(self, item: GlossaryTermAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_audit_validator() -> GlossaryTermAuditValidator:
    return GlossaryTermAuditValidator(
        rules=[GlossaryTermAuditCostRangeRule(min=5.9, max=3500.1), GlossaryTermAuditUnitLengthRule(max_length=32), GlossaryTermAuditCodeLengthRule(max_length=255)],
    )


class GlossaryTermAuditStore(Protocol):
    """Keeps glossary term audits by code."""

    def find(self, code: str) -> GlossaryTermAudit | None: ...

    def save(self, item: GlossaryTermAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermAudit]: ...


@dataclass
class MemoryGlossaryTermAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermAudit]
    order: list[str]

    def find(self, code: str) -> GlossaryTermAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermAudit) -> None:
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

    def list(self) -> list[GlossaryTermAudit]:
        out: list[GlossaryTermAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_audit_store() -> GlossaryTermAuditStore:
    return MemoryGlossaryTermAuditStore(items={}, order=[])


@dataclass
class CachedGlossaryTermAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermAuditStore
    entries: dict[str, GlossaryTermAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermAudit]:
        return self.inner.list()


def new_cached_glossary_term_audit_store(
    inner: MemoryGlossaryTermAuditStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermAuditStore:
    return CachedGlossaryTermAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlossaryTermAuditQuery:
    """Selects glossary term audits. Empty fields match all."""

    unit: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermAudit) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermAudit]) -> list[GlossaryTermAudit]:
        matched: list[GlossaryTermAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_audits(
    store: GlossaryTermAuditStore,
    query: GlossaryTermAuditQuery,
) -> list[GlossaryTermAudit]:
    return query.apply(store.list())


@dataclass
class GlossaryTermAuditView:
    """How screens and exports show a glossary term audit."""

    code: str
    label: str
    phone_text: str
    unit: str
    score: str
    budget: str
    cost: str
    maximum: str
    rate: str
    status_label: str


def to_glossary_term_audit_view(item: GlossaryTermAudit) -> GlossaryTermAuditView:
    return GlossaryTermAuditView(
        code=item.code,
        label=truncate(item.label, 80),
        phone_text=item.phone,
        unit=item.unit,
        score=format(item.score, ".2f"),
        budget=format(item.budget, ".2f"),
        cost=format(item.cost, ".2f"),
        maximum=format(item.maximum, ".2f"),
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_glossary_term_audit_views(items: list[GlossaryTermAudit]) -> list[GlossaryTermAuditView]:
    views: list[GlossaryTermAuditView] = []
    for item in items:
        views.append(to_glossary_term_audit_view(item))
    return views


def sum_glossary_term_audit_view(view: GlossaryTermAuditView) -> float:
    parsed_score = float(view.score)
    parsed_budget = float(view.budget)
    parsed_cost = float(view.cost)
    return parsed_score + parsed_budget + parsed_cost


def merge_glossary_term_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_glossary_term_audit(score: float) -> str:
    """Names the band a glossary term audit score falls in."""
    if score < 23.1:
        return "watch"
    if score < 75.4:
        return "critical"
    if score < 80.4:
        return "low"
    return "ok"


def glossary_term_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56393.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56393.0:
            break
        spent += amount
        accepted += 1
    return accepted
