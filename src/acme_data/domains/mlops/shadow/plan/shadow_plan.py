"""Shadow plans: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ShadowPlanStatus(StrEnum):
    """Where a shadow plan is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ShadowPlan:
    """One shadow plan, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    watermark: int
    amount: float
    schema_version: int
    tags: list[str]
    owner_id: str
    attempts: int
    feature_name: str
    expires_at: int
    status: ShadowPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowPlanStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ShadowPlanStatus) -> bool:
        match self.status:
            case ShadowPlanStatus.NEW:
                match next_:
                    case ShadowPlanStatus.QUEUED | ShadowPlanStatus.FAILED:
                        return True
                return False
            case ShadowPlanStatus.QUEUED:
                return next_ == ShadowPlanStatus.FAILED
            case ShadowPlanStatus.RUNNING:
                match next_:
                    case ShadowPlanStatus.DONE:
                        return True
                return False
            case ShadowPlanStatus.DONE:
                match next_:
                    case ShadowPlanStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.schema_version) * float(self.attempts), 2)

    def copy(self) -> ShadowPlan:
        return ShadowPlan(
            code=self.code,
            label=self.label,
            channel=self.channel,
            watermark=self.watermark,
            amount=self.amount,
            schema_version=self.schema_version,
            tags=self.tags,
            owner_id=self.owner_id,
            attempts=self.attempts,
            feature_name=self.feature_name,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_shadow_plan(code: str, label: str) -> ShadowPlan:
    """Starts a shadow plan in status new."""
    return ShadowPlan(
        code=code,
        label=label,
        channel="",
        watermark=0,
        amount=0.0,
        schema_version=0,
        tags=[],
        owner_id="",
        attempts=0,
        feature_name="",
        expires_at=0,
        status=ShadowPlanStatus.NEW,
    )


class ShadowPlanRule(Protocol):
    """A rule a shadow plan must pass. Check returns its problems, or none."""

    def check(self, item: ShadowPlan) -> list[str]: ...


@dataclass
class ShadowPlanCodePrefixRule:
    prefix: str

    def check(self, item: ShadowPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowPlanRequiredChannelRule:
    message: str

    def check(self, item: ShadowPlan) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowPlanAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ShadowPlan) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowPlanSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ShadowPlan) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ShadowPlanValidator:
    """Runs every rule of a shadow plan."""

    rules: list[ShadowPlanRule]

    def validate(self, item: ShadowPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_plan_validator() -> ShadowPlanValidator:
    return ShadowPlanValidator(
        rules=[ShadowPlanCodePrefixRule(prefix="Q"), ShadowPlanRequiredChannelRule(message="shadow plan needs a value"), ShadowPlanAttemptsRangeRule(min=16, max=64), ShadowPlanSchemaVersionRangeRule(min=64, max=120)],
    )


class ShadowPlanStore(Protocol):
    """Keeps shadow plans by code."""

    def find(self, code: str) -> ShadowPlan | None: ...

    def save(self, item: ShadowPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowPlan]: ...


@dataclass
class MemoryShadowPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowPlan]
    order: list[str]

    def find(self, code: str) -> ShadowPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowPlan) -> None:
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

    def list(self) -> list[ShadowPlan]:
        out: list[ShadowPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_plan_store() -> ShadowPlanStore:
    return MemoryShadowPlanStore(items={}, order=[])


@dataclass
class CachedShadowPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowPlanStore
    entries: dict[str, ShadowPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowPlan]:
        return self.inner.list()


def new_cached_shadow_plan_store(inner: MemoryShadowPlanStore, ttl: int, clock: Clock) -> ShadowPlanStore:
    return CachedShadowPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowPlanQuery:
    """Selects shadow plans. Empty fields match all."""

    channel: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowPlan) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowPlan]) -> list[ShadowPlan]:
        matched: list[ShadowPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_plans(store: ShadowPlanStore, query: ShadowPlanQuery) -> list[ShadowPlan]:
    return query.apply(store.list())


@dataclass
class ShadowPlanView:
    """How screens and exports show a shadow plan."""

    code: str
    label_text: str
    channel: str
    watermark_text: str
    amount: str
    schema_version: str
    owner_id: str
    attempts_text: str
    feature_name: str
    expires_at_text: str
    status_label: str


def to_shadow_plan_view(item: ShadowPlan) -> ShadowPlanView:
    return ShadowPlanView(
        code=truncate(item.code, 40),
        label_text=item.label,
        channel=item.channel,
        watermark_text=str(item.watermark),
        amount=format(item.amount, ".2f"),
        schema_version=str(item.schema_version),
        owner_id=truncate(item.owner_id, 80),
        attempts_text=str(item.attempts),
        feature_name=item.feature_name,
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_plan_views(items: list[ShadowPlan]) -> list[ShadowPlanView]:
    views: list[ShadowPlanView] = []
    for item in items:
        views.append(to_shadow_plan_view(item))
    return views


def sum_shadow_plan_view(view: ShadowPlanView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_amount = float(view.amount)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_watermark) + parsed_amount + float(parsed_schema_version)


@dataclass
class ShadowPlanCoordinator:
    """Moves shadow plans through their life cycle and keeps a journal of what it did."""

    store: ShadowPlanStore
    validator: ShadowPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowPlanStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowPlanStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_shadow_plan_coordinator(store: ShadowPlanStore, clock: Clock) -> ShadowPlanCoordinator:
    return ShadowPlanCoordinator(store=store, validator=default_shadow_plan_validator(), clock=clock, journal=[])


def merge_shadow_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95191.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95191.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_shadow_plan_code(code: str) -> str:
    """Puts a shadow plan code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"
