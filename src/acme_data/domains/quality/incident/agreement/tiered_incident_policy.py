"""Tiered incident policies: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class TieredIncidentPolicyStatus(StrEnum):
    """Where a tiered incident policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredIncidentPolicy:
    """A tiered incident policy. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    priority: int
    sequence: int
    active: bool
    model_id: str
    unit: str
    rate: float
    feature_name: str
    limit: int
    status: TieredIncidentPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredIncidentPolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredIncidentPolicyStatus) -> bool:
        match self.status:
            case TieredIncidentPolicyStatus.OPEN:
                match next_:
                    case TieredIncidentPolicyStatus.REOPENED | TieredIncidentPolicyStatus.ARCHIVED:
                        return True
                return False
            case TieredIncidentPolicyStatus.IN_REVIEW:
                match next_:
                    case TieredIncidentPolicyStatus.RESOLVED | TieredIncidentPolicyStatus.ARCHIVED:
                        return True
                return False
            case TieredIncidentPolicyStatus.RESOLVED:
                match next_:
                    case TieredIncidentPolicyStatus.REOPENED | TieredIncidentPolicyStatus.ARCHIVED:
                        return True
                return False
            case TieredIncidentPolicyStatus.REOPENED:
                return next_ == TieredIncidentPolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredIncidentPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered incident policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered incident policy'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.priority) * self.rate, 2)

    def copy(self) -> TieredIncidentPolicy:
        return TieredIncidentPolicy(
            code=self.code,
            name=self.name,
            locale=self.locale,
            priority=self.priority,
            sequence=self.sequence,
            active=self.active,
            model_id=self.model_id,
            unit=self.unit,
            rate=self.rate,
            feature_name=self.feature_name,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_incident_policy(code: str, name: str) -> TieredIncidentPolicy:
    """Starts a tiered incident policy in status open."""
    return TieredIncidentPolicy(
        code=code,
        name=name,
        locale="",
        priority=0,
        sequence=0,
        active=False,
        model_id="",
        unit="",
        rate=0.0,
        feature_name="",
        limit=0,
        status=TieredIncidentPolicyStatus.OPEN,
    )


class TieredIncidentPolicyRule(Protocol):
    """A rule a tiered incident policy must pass. Check returns its problems, or none."""

    def check(self, item: TieredIncidentPolicy) -> list[str]: ...


@dataclass
class TieredIncidentPolicyPriorityRangeRule:
    min: int
    max: int

    def check(self, item: TieredIncidentPolicy) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredIncidentPolicyActiveGuardRule:
    limit: int

    def check(self, item: TieredIncidentPolicy) -> list[str]:
        if item.active and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while active"]
        return []


@dataclass
class TieredIncidentPolicyRequiredNameRule:
    message: str

    def check(self, item: TieredIncidentPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredIncidentPolicyAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: TieredIncidentPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is below minimum"]
        return []


@dataclass
class TieredIncidentPolicyCodeLengthRule:
    max_length: int

    def check(self, item: TieredIncidentPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredIncidentPolicyRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredIncidentPolicy) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredIncidentPolicyValidator:
    """Runs every rule of a tiered incident policy."""

    rules: list[TieredIncidentPolicyRule]

    def validate(self, item: TieredIncidentPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredIncidentPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredIncidentPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_incident_policy_validator() -> TieredIncidentPolicyValidator:
    return TieredIncidentPolicyValidator(
        rules=[TieredIncidentPolicyPriorityRangeRule(min=1000, max=1000), TieredIncidentPolicyActiveGuardRule(limit=16), TieredIncidentPolicyRequiredNameRule(message="tiered incident policy needs an entry"), TieredIncidentPolicyAllowedFeatureNameRule(allowed=["rolling", "manual"]), TieredIncidentPolicyCodeLengthRule(max_length=120), TieredIncidentPolicyRateRangeRule(min=8.4, max=3048.5)],
    )


class TieredIncidentPolicyStore(Protocol):
    """Keeps tiered incident policies by code."""

    def find(self, code: str) -> TieredIncidentPolicy | None: ...

    def save(self, item: TieredIncidentPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredIncidentPolicy]: ...


@dataclass
class MemoryTieredIncidentPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredIncidentPolicy]
    order: list[str]

    def find(self, code: str) -> TieredIncidentPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredIncidentPolicy) -> None:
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

    def list(self) -> list[TieredIncidentPolicy]:
        out: list[TieredIncidentPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_incident_policy_store() -> TieredIncidentPolicyStore:
    return MemoryTieredIncidentPolicyStore(items={}, order=[])


@dataclass
class CachedTieredIncidentPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredIncidentPolicyStore
    entries: dict[str, TieredIncidentPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredIncidentPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredIncidentPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredIncidentPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredIncidentPolicy]:
        return self.inner.list()


def new_cached_tiered_incident_policy_store(
    inner: MemoryTieredIncidentPolicyStore,
    ttl: int,
    clock: Clock,
) -> TieredIncidentPolicyStore:
    return CachedTieredIncidentPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredIncidentPolicyQuery:
    """Selects tiered incident policies. Empty fields match all."""

    locale: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredIncidentPolicy) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredIncidentPolicy]) -> list[TieredIncidentPolicy]:
        matched: list[TieredIncidentPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_incident_policies(
    store: TieredIncidentPolicyStore,
    query: TieredIncidentPolicyQuery,
) -> list[TieredIncidentPolicy]:
    return query.apply(store.list())


@dataclass
class TieredIncidentPolicyView:
    """How screens and exports show a tiered incident policy."""

    code: str
    name_text: str
    locale_text: str
    priority: str
    sequence: str
    active_text: str
    model_id_text: str
    unit_text: str
    rate: str
    feature_name: str
    limit_text: str
    status_label: str


def to_tiered_incident_policy_view(item: TieredIncidentPolicy) -> TieredIncidentPolicyView:
    return TieredIncidentPolicyView(
        code=item.code,
        name_text=truncate(item.name, 80),
        locale_text=item.locale,
        priority=str(item.priority),
        sequence=str(item.sequence),
        active_text=f"{item.active}",
        model_id_text=item.model_id,
        unit_text=item.unit,
        rate=format(item.rate, ".2f"),
        feature_name=item.feature_name,
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_incident_policy_views(items: list[TieredIncidentPolicy]) -> list[TieredIncidentPolicyView]:
    views: list[TieredIncidentPolicyView] = []
    for item in items:
        views.append(to_tiered_incident_policy_view(item))
    return views


def sum_tiered_incident_policy_view(view: TieredIncidentPolicyView) -> float:
    parsed_priority = int(view.priority)
    parsed_sequence = int(view.sequence)
    parsed_rate = float(view.rate)
    return float(parsed_priority) + float(parsed_sequence) + parsed_rate


@dataclass
class TieredIncidentPolicyService:
    """Moves tiered incident policies through their life cycle and keeps a journal of what it did."""

    store: TieredIncidentPolicyStore
    validator: TieredIncidentPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered incident policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredIncidentPolicyStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered incident policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredIncidentPolicyStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_tiered_incident_policy_service(
    store: TieredIncidentPolicyStore,
    clock: Clock,
) -> TieredIncidentPolicyService:
    return TieredIncidentPolicyService(
        store=store,
        validator=default_tiered_incident_policy_validator(),
        clock=clock,
        journal=[],
    )


def classify_tiered_incident_policy(score: float) -> str:
    """Names the band a tiered incident policy score falls in."""
    if score < 56.1:
        return "ok"
    if score < 65.9:
        return "medium"
    return "critical"


def merge_tiered_incident_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_incident_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
