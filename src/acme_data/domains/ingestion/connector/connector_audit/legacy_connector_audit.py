"""Legacy connector audits: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.snapshot.global_cursor_milestone import global_cursor_milestone_weight
from acme_data.domains.ingestion.cursor.snapshot.seasonal_cursor_window import SeasonalCursorWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class LegacyConnectorAuditStatus(StrEnum):
    """Where a legacy connector audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyConnectorAudit:
    """A legacy connector audit. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    category: str
    reviewer: str
    margin: float
    tags: list[str]
    phone: str
    score: float
    weight: float
    batch_size: int
    status: LegacyConnectorAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConnectorAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyConnectorAuditStatus) -> bool:
        match self.status:
            case LegacyConnectorAuditStatus.REQUESTED:
                match next_:
                    case LegacyConnectorAuditStatus.REVOKED:
                        return True
                return False
            case LegacyConnectorAuditStatus.GRANTED:
                match next_:
                    case LegacyConnectorAuditStatus.REVOKED | LegacyConnectorAuditStatus.EXPIRED:
                        return True
                return False
            case LegacyConnectorAuditStatus.REVOKED:
                match next_:
                    case LegacyConnectorAuditStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConnectorAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy connector audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.batch_size) - self.weight, 2)

    def copy(self) -> LegacyConnectorAudit:
        return LegacyConnectorAudit(
            code=self.code,
            title=self.title,
            limit=self.limit,
            category=self.category,
            reviewer=self.reviewer,
            margin=self.margin,
            tags=self.tags,
            phone=self.phone,
            score=self.score,
            weight=self.weight,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_connector_audit(code: str, title: str) -> LegacyConnectorAudit:
    """Starts a legacy connector audit in status requested."""
    return LegacyConnectorAudit(
        code=code,
        title=title,
        limit=0,
        category="",
        reviewer="",
        margin=0.0,
        tags=[],
        phone="",
        score=0.0,
        weight=0.0,
        batch_size=0,
        status=LegacyConnectorAuditStatus.REQUESTED,
    )


class LegacyConnectorAuditRule(Protocol):
    """A rule a legacy connector audit must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConnectorAudit) -> list[str]: ...


@dataclass
class LegacyConnectorAuditTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LegacyConnectorAudit) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LegacyConnectorAuditRequiredTitleRule:
    message: str

    def check(self, item: LegacyConnectorAudit) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConnectorAuditScoreRangeRule:
    min: float
    max: float

    def check(self, item: LegacyConnectorAudit) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class LegacyConnectorAuditWeightRangeRule:
    min: float
    max: float

    def check(self, item: LegacyConnectorAudit) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyConnectorAuditAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: LegacyConnectorAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is inconsistent"]
        return []


@dataclass
class LegacyConnectorAuditValidator:
    """Runs every rule of a legacy connector audit."""

    rules: list[LegacyConnectorAuditRule]

    def validate(self, item: LegacyConnectorAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyConnectorAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConnectorAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_connector_audit_validator() -> LegacyConnectorAuditValidator:
    return LegacyConnectorAuditValidator(
        rules=[LegacyConnectorAuditTagsLimitRule(max_count=32, banned=["fallback", "tiered"]), LegacyConnectorAuditRequiredTitleRule(message="legacy connector audit needs this field"), LegacyConnectorAuditScoreRangeRule(min=4.8, max=3548.8), LegacyConnectorAuditWeightRangeRule(min=7.1, max=4564.2), LegacyConnectorAuditAllowedPhoneRule(allowed=["regional", "default"])],
    )


class LegacyConnectorAuditStore(Protocol):
    """Keeps legacy connector audits by code."""

    def find(self, code: str) -> LegacyConnectorAudit | None: ...

    def save(self, item: LegacyConnectorAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyConnectorAudit]: ...


@dataclass
class MemoryLegacyConnectorAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyConnectorAudit]
    order: list[str]

    def find(self, code: str) -> LegacyConnectorAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyConnectorAudit) -> None:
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

    def list(self) -> list[LegacyConnectorAudit]:
        out: list[LegacyConnectorAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_connector_audit_store() -> LegacyConnectorAuditStore:
    return MemoryLegacyConnectorAuditStore(items={}, order=[])


@dataclass
class CachedLegacyConnectorAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyConnectorAuditStore
    entries: dict[str, LegacyConnectorAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyConnectorAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyConnectorAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyConnectorAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyConnectorAudit]:
        return self.inner.list()


def new_cached_legacy_connector_audit_store(
    inner: MemoryLegacyConnectorAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyConnectorAuditStore:
    return CachedLegacyConnectorAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyConnectorAuditQuery:
    """Selects legacy connector audits. Empty fields match all."""

    category: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyConnectorAudit) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyConnectorAudit]) -> list[LegacyConnectorAudit]:
        matched: list[LegacyConnectorAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_connector_audits(
    store: LegacyConnectorAuditStore,
    query: LegacyConnectorAuditQuery,
) -> list[LegacyConnectorAudit]:
    return query.apply(store.list())


@dataclass
class LegacyConnectorAuditView:
    """How screens and exports show a legacy connector audit."""

    code: str
    title_text: str
    limit: str
    category: str
    reviewer: str
    margin: str
    phone: str
    score_text: str
    weight: str
    batch_size_text: str
    status_label: str


def to_legacy_connector_audit_view(item: LegacyConnectorAudit) -> LegacyConnectorAuditView:
    return LegacyConnectorAuditView(
        code=item.code,
        title_text=item.title,
        limit=str(item.limit),
        category=item.category,
        reviewer=truncate(item.reviewer, 40),
        margin=format(item.margin, ".2f"),
        phone=item.phone,
        score_text=format(item.score, ".2f"),
        weight=format(item.weight, ".2f"),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_connector_audit_views(items: list[LegacyConnectorAudit]) -> list[LegacyConnectorAuditView]:
    views: list[LegacyConnectorAuditView] = []
    for item in items:
        views.append(to_legacy_connector_audit_view(item))
    return views


def sum_legacy_connector_audit_view(view: LegacyConnectorAuditView) -> float:
    parsed_limit = int(view.limit)
    parsed_margin = float(view.margin)
    parsed_score = float(view.score_text)
    return float(parsed_limit) + parsed_margin + parsed_score


@dataclass
class LegacyConnectorAuditDesk:
    """Moves legacy connector audits through their life cycle and keeps a journal of what it did."""

    store: LegacyConnectorAuditStore
    validator: LegacyConnectorAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy connector audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyConnectorAuditStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy connector audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyConnectorAuditStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_legacy_connector_audit_desk(store: LegacyConnectorAuditStore, clock: Clock) -> LegacyConnectorAuditDesk:
    return LegacyConnectorAuditDesk(
        store=store,
        validator=default_legacy_connector_audit_validator(),
        clock=clock,
        journal=[],
    )


def legacy_connector_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_connector_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85613.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85613.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_cursor_windows_for_audit(items: list[SeasonalCursorWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_connector_audits_from_window(items: list[SeasonalCursorWindow]) -> list[LegacyConnectorAudit]:
    out: list[LegacyConnectorAudit] = []
    for item in items:
        derived = new_legacy_connector_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_legacy_connector_audit(item: LegacyConnectorAudit) -> float:
    return global_cursor_milestone_weight(7, True)
