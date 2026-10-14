"""Legacy budget rollups: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyBudgetRollupStatus(StrEnum):
    """Where a legacy budget rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyBudgetRollup:
    """A legacy budget rollup as the budget team keeps it."""

    code: str
    name: str
    notes: str
    feature_name: str
    channel: str
    source: str
    partition: str
    quantity: int
    status: LegacyBudgetRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBudgetRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyBudgetRollupStatus) -> bool:
        match self.status:
            case LegacyBudgetRollupStatus.IDLE:
                return next_ == LegacyBudgetRollupStatus.WARMING or next_ == LegacyBudgetRollupStatus.STOPPED
            case LegacyBudgetRollupStatus.WARMING:
                match next_:
                    case LegacyBudgetRollupStatus.READY | LegacyBudgetRollupStatus.DRAINING:
                        return True
                return False
            case LegacyBudgetRollupStatus.READY:
                return next_ == LegacyBudgetRollupStatus.DRAINING or next_ == LegacyBudgetRollupStatus.STOPPED
            case LegacyBudgetRollupStatus.DRAINING:
                match next_:
                    case LegacyBudgetRollupStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyBudgetRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy budget rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> LegacyBudgetRollup:
        return LegacyBudgetRollup(
            code=self.code,
            name=self.name,
            notes=self.notes,
            feature_name=self.feature_name,
            channel=self.channel,
            source=self.source,
            partition=self.partition,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_budget_rollup(code: str, name: str) -> LegacyBudgetRollup:
    """Starts a legacy budget rollup in status idle."""
    return LegacyBudgetRollup(
        code=code,
        name=name,
        notes="",
        feature_name="",
        channel="",
        source="",
        partition="",
        quantity=0,
        status=LegacyBudgetRollupStatus.IDLE,
    )


class LegacyBudgetRollupRule(Protocol):
    """A rule a legacy budget rollup must pass. Check returns its problems, or none."""

    def check(self, item: LegacyBudgetRollup) -> list[str]: ...


@dataclass
class LegacyBudgetRollupQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyBudgetRollup) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class LegacyBudgetRollupCodePrefixRule:
    prefix: str

    def check(self, item: LegacyBudgetRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyBudgetRollupRequiredNotesRule:
    message: str

    def check(self, item: LegacyBudgetRollup) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBudgetRollupNotesLengthRule:
    max_length: int

    def check(self, item: LegacyBudgetRollup) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBudgetRollupAllowedChannelRule:
    allowed: list[str]

    def check(self, item: LegacyBudgetRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is below minimum"]
        return []


@dataclass
class LegacyBudgetRollupRequiredNameRule:
    message: str

    def check(self, item: LegacyBudgetRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyBudgetRollupValidator:
    """Runs every rule of a legacy budget rollup."""

    rules: list[LegacyBudgetRollupRule]

    def validate(self, item: LegacyBudgetRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyBudgetRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyBudgetRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_budget_rollup_validator() -> LegacyBudgetRollupValidator:
    return LegacyBudgetRollupValidator(
        rules=[LegacyBudgetRollupQuantityRangeRule(min=16, max=64), LegacyBudgetRollupCodePrefixRule(prefix="ACM"), LegacyBudgetRollupRequiredNotesRule(message="legacy budget rollup needs an entry"), LegacyBudgetRollupNotesLengthRule(max_length=32), LegacyBudgetRollupAllowedChannelRule(allowed=["pending"]), LegacyBudgetRollupRequiredNameRule(message="legacy budget rollup needs a value")],
    )


class LegacyBudgetRollupStore(Protocol):
    """Keeps legacy budget rollups by code."""

    def find(self, code: str) -> LegacyBudgetRollup | None: ...

    def save(self, item: LegacyBudgetRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyBudgetRollup]: ...


@dataclass
class MemoryLegacyBudgetRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyBudgetRollup]
    order: list[str]

    def find(self, code: str) -> LegacyBudgetRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyBudgetRollup) -> None:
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

    def list(self) -> list[LegacyBudgetRollup]:
        out: list[LegacyBudgetRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_budget_rollup_store() -> LegacyBudgetRollupStore:
    return MemoryLegacyBudgetRollupStore(items={}, order=[])


@dataclass
class CachedLegacyBudgetRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyBudgetRollupStore
    entries: dict[str, LegacyBudgetRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyBudgetRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyBudgetRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyBudgetRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyBudgetRollup]:
        return self.inner.list()


def new_cached_legacy_budget_rollup_store(
    inner: MemoryLegacyBudgetRollupStore,
    ttl: int,
    clock: Clock,
) -> LegacyBudgetRollupStore:
    return CachedLegacyBudgetRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyBudgetRollupQuery:
    """Selects legacy budget rollups. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyBudgetRollup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyBudgetRollup]) -> list[LegacyBudgetRollup]:
        matched: list[LegacyBudgetRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_budget_rollups(
    store: LegacyBudgetRollupStore,
    query: LegacyBudgetRollupQuery,
) -> list[LegacyBudgetRollup]:
    return query.apply(store.list())


@dataclass
class LegacyBudgetRollupView:
    """How screens and exports show a legacy budget rollup."""

    code: str
    name: str
    notes_text: str
    feature_name: str
    channel_text: str
    source: str
    partition_text: str
    quantity_text: str
    status_label: str


def to_legacy_budget_rollup_view(item: LegacyBudgetRollup) -> LegacyBudgetRollupView:
    return LegacyBudgetRollupView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 64),
        notes_text=item.notes,
        feature_name=item.feature_name,
        channel_text=item.channel,
        source=item.source,
        partition_text=item.partition,
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_budget_rollup_views(items: list[LegacyBudgetRollup]) -> list[LegacyBudgetRollupView]:
    views: list[LegacyBudgetRollupView] = []
    for item in items:
        views.append(to_legacy_budget_rollup_view(item))
    return views


def sum_legacy_budget_rollup_view(view: LegacyBudgetRollupView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class LegacyBudgetRollupDesk:
    """Moves legacy budget rollups through their life cycle and keeps a journal of what it did."""

    store: LegacyBudgetRollupStore
    validator: LegacyBudgetRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy budget rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyBudgetRollupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy budget rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyBudgetRollupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_legacy_budget_rollup_desk(store: LegacyBudgetRollupStore, clock: Clock) -> LegacyBudgetRollupDesk:
    return LegacyBudgetRollupDesk(
        store=store,
        validator=default_legacy_budget_rollup_validator(),
        clock=clock,
        journal=[],
    )


def legacy_budget_rollup_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_legacy_budget_rollup(score: float) -> str:
    """Names the band a legacy budget rollup score falls in."""
    if score < 5.3:
        return "critical"
    if score < 78.5:
        return "high"
    if score < 91.5:
        return "medium"
    return "watch"


def merge_legacy_budget_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_budget_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-budget-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
