"""Consumer lag policies: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsumerLagPolicyStatus(StrEnum):
    """Where a consumer lag policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConsumerLagPolicy:
    """The record of a consumer lag policy and its current status."""

    code: str
    title: str
    threshold: float
    sample_rate: float
    region: str
    name: str
    cost: float
    notes: str
    timezone: str
    retries: int
    status: ConsumerLagPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagPolicyStatus) -> bool:
        match self.status:
            case ConsumerLagPolicyStatus.REQUESTED:
                match next_:
                    case ConsumerLagPolicyStatus.REVOKED:
                        return True
                return False
            case ConsumerLagPolicyStatus.GRANTED:
                match next_:
                    case ConsumerLagPolicyStatus.REVOKED | ConsumerLagPolicyStatus.EXPIRED:
                        return True
                return False
            case ConsumerLagPolicyStatus.REVOKED:
                match next_:
                    case ConsumerLagPolicyStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(self.cost + self.sample_rate, 2)

    def copy(self) -> ConsumerLagPolicy:
        return ConsumerLagPolicy(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            sample_rate=self.sample_rate,
            region=self.region,
            name=self.name,
            cost=self.cost,
            notes=self.notes,
            timezone=self.timezone,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_consumer_lag_policy(code: str, title: str) -> ConsumerLagPolicy:
    """Starts a consumer lag policy in status requested."""
    return ConsumerLagPolicy(
        code=code,
        title=title,
        threshold=0.0,
        sample_rate=0.0,
        region="",
        name="",
        cost=0.0,
        notes="",
        timezone="",
        retries=0,
        status=ConsumerLagPolicyStatus.REQUESTED,
    )


class ConsumerLagPolicyRule(Protocol):
    """A rule a consumer lag policy must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagPolicy) -> list[str]: ...


@dataclass
class ConsumerLagPolicyTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagPolicyAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ConsumerLagPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is unknown"]
        return []


@dataclass
class ConsumerLagPolicyRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagPolicy) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagPolicyRegionLengthRule:
    max_length: int

    def check(self, item: ConsumerLagPolicy) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagPolicyRequiredRegionRule:
    message: str

    def check(self, item: ConsumerLagPolicy) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagPolicyCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagPolicyValidator:
    """Runs every rule of a consumer lag policy."""

    rules: list[ConsumerLagPolicyRule]

    def validate(self, item: ConsumerLagPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_policy_validator() -> ConsumerLagPolicyValidator:
    return ConsumerLagPolicyValidator(
        rules=[ConsumerLagPolicyTitleLengthRule(max_length=86400), ConsumerLagPolicyAllowedTimezoneRule(allowed=["primary", "lenient"]), ConsumerLagPolicyRetriesRangeRule(min=64, max=3600), ConsumerLagPolicyRegionLengthRule(max_length=80), ConsumerLagPolicyRequiredRegionRule(message="consumer lag policy needs a value"), ConsumerLagPolicyCodePrefixRule(prefix="ACM")],
    )


class ConsumerLagPolicyStore(Protocol):
    """Keeps consumer lag policies by code."""

    def find(self, code: str) -> ConsumerLagPolicy | None: ...

    def save(self, item: ConsumerLagPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagPolicy]: ...


@dataclass
class MemoryConsumerLagPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagPolicy]
    order: list[str]

    def find(self, code: str) -> ConsumerLagPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagPolicy) -> None:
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

    def list(self) -> list[ConsumerLagPolicy]:
        out: list[ConsumerLagPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_policy_store() -> ConsumerLagPolicyStore:
    return MemoryConsumerLagPolicyStore(items={}, order=[])


@dataclass
class CachedConsumerLagPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagPolicyStore
    entries: dict[str, ConsumerLagPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagPolicy]:
        return self.inner.list()


def new_cached_consumer_lag_policy_store(
    inner: MemoryConsumerLagPolicyStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagPolicyStore:
    return CachedConsumerLagPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagPolicyQuery:
    """Selects consumer lag policies. Empty fields match all."""

    region: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagPolicy) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagPolicy]) -> list[ConsumerLagPolicy]:
        matched: list[ConsumerLagPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_policies(
    store: ConsumerLagPolicyStore,
    query: ConsumerLagPolicyQuery,
) -> list[ConsumerLagPolicy]:
    return query.apply(store.list())


@dataclass
class ConsumerLagPolicyReport:
    """Totals of consumer lag policies by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_consumer_lag_policy_report(
    title: str,
    items: list[ConsumerLagPolicy],
    clock: Clock,
) -> ConsumerLagPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsumerLagPolicyManager:
    """Moves consumer lag policies through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagPolicyStore
    validator: ConsumerLagPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagPolicyStatus.EXPIRED)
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


def new_consumer_lag_policy_manager(store: ConsumerLagPolicyStore, clock: Clock) -> ConsumerLagPolicyManager:
    return ConsumerLagPolicyManager(
        store=store,
        validator=default_consumer_lag_policy_validator(),
        clock=clock,
        journal=[],
    )


def consumer_lag_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79287.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79287.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_consumer_lag_policy_code(code: str) -> str:
    """Puts a consumer lag policy code in its canonical CLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLP-"):
        return clean
    return f"CLP-{clean.replace(' ', '-')}"


def consumer_lag_policy_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def consumer_lag_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
