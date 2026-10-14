"""Tiered rule set rollups: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredRuleSetRollupStatus(StrEnum):
    """Where a tiered rule set rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredRuleSetRollup:
    """A tiered rule set rollup. Its code is unique within a tenant."""

    code: str
    name: str
    accuracy: float
    model_id: str
    locale: str
    owner_team: str
    channel: str
    grace_days: int
    version: int
    freshness_hours: int
    status: TieredRuleSetRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRuleSetRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredRuleSetRollupStatus) -> bool:
        match self.status:
            case TieredRuleSetRollupStatus.PLANNED:
                match next_:
                    case TieredRuleSetRollupStatus.SCHEDULED | TieredRuleSetRollupStatus.CANCELLED:
                        return True
                return False
            case TieredRuleSetRollupStatus.SCHEDULED:
                return next_ == TieredRuleSetRollupStatus.IN_PROGRESS or next_ == TieredRuleSetRollupStatus.COMPLETED
            case TieredRuleSetRollupStatus.IN_PROGRESS:
                match next_:
                    case TieredRuleSetRollupStatus.COMPLETED | TieredRuleSetRollupStatus.CANCELLED:
                        return True
                return False
            case TieredRuleSetRollupStatus.COMPLETED:
                return next_ == TieredRuleSetRollupStatus.CANCELLED
        return False

    def move_to(self, next_: TieredRuleSetRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rule set rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_exposure(self) -> float:
        return round(float(self.freshness_hours) + float(self.version), 2)

    def copy(self) -> TieredRuleSetRollup:
        return TieredRuleSetRollup(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            model_id=self.model_id,
            locale=self.locale,
            owner_team=self.owner_team,
            channel=self.channel,
            grace_days=self.grace_days,
            version=self.version,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_rule_set_rollup(code: str, name: str) -> TieredRuleSetRollup:
    """Starts a tiered rule set rollup in status planned."""
    return TieredRuleSetRollup(
        code=code,
        name=name,
        accuracy=0.0,
        model_id="",
        locale="",
        owner_team="",
        channel="",
        grace_days=0,
        version=0,
        freshness_hours=0,
        status=TieredRuleSetRollupStatus.PLANNED,
    )


class TieredRuleSetRollupRule(Protocol):
    """A rule a tiered rule set rollup must pass. Check returns its problems, or none."""

    def check(self, item: TieredRuleSetRollup) -> list[str]: ...


@dataclass
class TieredRuleSetRollupCodePrefixRule:
    prefix: str

    def check(self, item: TieredRuleSetRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredRuleSetRollupGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredRuleSetRollup) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class TieredRuleSetRollupNameLengthRule:
    max_length: int

    def check(self, item: TieredRuleSetRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRuleSetRollupRequiredLocaleRule:
    message: str

    def check(self, item: TieredRuleSetRollup) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRuleSetRollupVersionRangeRule:
    min: int
    max: int

    def check(self, item: TieredRuleSetRollup) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class TieredRuleSetRollupRequiredCodeRule:
    message: str

    def check(self, item: TieredRuleSetRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRuleSetRollupValidator:
    """Runs every rule of a tiered rule set rollup."""

    rules: list[TieredRuleSetRollupRule]

    def validate(self, item: TieredRuleSetRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredRuleSetRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRuleSetRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_rule_set_rollup_validator() -> TieredRuleSetRollupValidator:
    return TieredRuleSetRollupValidator(
        rules=[TieredRuleSetRollupCodePrefixRule(prefix="ACM"), TieredRuleSetRollupGraceDaysRangeRule(min=16, max=120), TieredRuleSetRollupNameLengthRule(max_length=64), TieredRuleSetRollupRequiredLocaleRule(message="tiered rule set rollup needs this field"), TieredRuleSetRollupVersionRangeRule(min=16, max=3600), TieredRuleSetRollupRequiredCodeRule(message="tiered rule set rollup needs this field")],
    )


class TieredRuleSetRollupStore(Protocol):
    """Keeps tiered rule set rollups by code."""

    def find(self, code: str) -> TieredRuleSetRollup | None: ...

    def save(self, item: TieredRuleSetRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRuleSetRollup]: ...


@dataclass
class MemoryTieredRuleSetRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRuleSetRollup]
    order: list[str]

    def find(self, code: str) -> TieredRuleSetRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRuleSetRollup) -> None:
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

    def list(self) -> list[TieredRuleSetRollup]:
        out: list[TieredRuleSetRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_rule_set_rollup_store() -> TieredRuleSetRollupStore:
    return MemoryTieredRuleSetRollupStore(items={}, order=[])


@dataclass
class CachedTieredRuleSetRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRuleSetRollupStore
    entries: dict[str, TieredRuleSetRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRuleSetRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRuleSetRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRuleSetRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRuleSetRollup]:
        return self.inner.list()


def new_cached_tiered_rule_set_rollup_store(
    inner: MemoryTieredRuleSetRollupStore,
    ttl: int,
    clock: Clock,
) -> TieredRuleSetRollupStore:
    return CachedTieredRuleSetRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRuleSetRollupQuery:
    """Selects tiered rule set rollups. Empty fields match all."""

    locale: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRuleSetRollup) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRuleSetRollup]) -> list[TieredRuleSetRollup]:
        matched: list[TieredRuleSetRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_rule_set_rollups(
    store: TieredRuleSetRollupStore,
    query: TieredRuleSetRollupQuery,
) -> list[TieredRuleSetRollup]:
    return query.apply(store.list())


@dataclass
class TieredRuleSetRollupReport:
    """Totals of tiered rule set rollups by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_tiered_rule_set_rollup_report(
    title: str,
    items: list[TieredRuleSetRollup],
    clock: Clock,
) -> TieredRuleSetRollupReport:
    groups: dict[str, list[TieredRuleSetRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredRuleSetRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return TieredRuleSetRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredRuleSetRollupService:
    """Moves tiered rule set rollups through their life cycle and keeps a journal of what it did."""

    store: TieredRuleSetRollupStore
    validator: TieredRuleSetRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rule set rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRuleSetRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rule set rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRuleSetRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_tiered_rule_set_rollup_service(store: TieredRuleSetRollupStore, clock: Clock) -> TieredRuleSetRollupService:
    return TieredRuleSetRollupService(
        store=store,
        validator=default_tiered_rule_set_rollup_validator(),
        clock=clock,
        journal=[],
    )


def tiered_rule_set_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57841.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57841.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_tiered_rule_set_rollup(score: float) -> str:
    """Names the band a tiered rule set rollup score falls in."""
    if score < 36.5:
        return "elevated"
    if score < 94.6:
        return "high"
    return "critical"
