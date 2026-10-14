"""Default replay bundles: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultReplayBundleStatus(StrEnum):
    """Where a default replay bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultReplayBundle:
    """A default replay bundle as the replay team keeps it."""

    code: str
    name: str
    maximum: float
    discount: float
    active: bool
    status: DefaultReplayBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultReplayBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultReplayBundleStatus) -> bool:
        match self.status:
            case DefaultReplayBundleStatus.IDLE:
                return next_ == DefaultReplayBundleStatus.WARMING
            case DefaultReplayBundleStatus.WARMING:
                match next_:
                    case DefaultReplayBundleStatus.DRAINING:
                        return True
                return False
            case DefaultReplayBundleStatus.READY:
                match next_:
                    case DefaultReplayBundleStatus.DRAINING:
                        return True
                return False
            case DefaultReplayBundleStatus.DRAINING:
                return next_ == DefaultReplayBundleStatus.STOPPED
        return False

    def move_to(self, next_: DefaultReplayBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default replay bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(self.maximum * self.discount, 2)

    def copy(self) -> DefaultReplayBundle:
        return DefaultReplayBundle(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            discount=self.discount,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_replay_bundle(code: str, name: str) -> DefaultReplayBundle:
    """Starts a default replay bundle in status idle."""
    return DefaultReplayBundle(
        code=code,
        name=name,
        maximum=0.0,
        discount=0.0,
        active=False,
        status=DefaultReplayBundleStatus.IDLE,
    )


class DefaultReplayBundleRule(Protocol):
    """A rule a default replay bundle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultReplayBundle) -> list[str]: ...


@dataclass
class DefaultReplayBundleRequiredNameRule:
    message: str

    def check(self, item: DefaultReplayBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultReplayBundleActiveGuardRule:
    limit: float

    def check(self, item: DefaultReplayBundle) -> list[str]:
        if item.active and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while active"]
        return []


@dataclass
class DefaultReplayBundleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultReplayBundle) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class DefaultReplayBundleValidator:
    """Runs every rule of a default replay bundle."""

    rules: list[DefaultReplayBundleRule]

    def validate(self, item: DefaultReplayBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultReplayBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultReplayBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_replay_bundle_validator() -> DefaultReplayBundleValidator:
    return DefaultReplayBundleValidator(
        rules=[DefaultReplayBundleRequiredNameRule(message="default replay bundle needs an entry"), DefaultReplayBundleActiveGuardRule(limit=8.5), DefaultReplayBundleMaximumRangeRule(min=2.2, max=2574.4)],
    )


class DefaultReplayBundleStore(Protocol):
    """Keeps default replay bundles by code."""

    def find(self, code: str) -> DefaultReplayBundle | None: ...

    def save(self, item: DefaultReplayBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultReplayBundle]: ...


@dataclass
class MemoryDefaultReplayBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultReplayBundle]
    order: list[str]

    def find(self, code: str) -> DefaultReplayBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultReplayBundle) -> None:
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

    def list(self) -> list[DefaultReplayBundle]:
        out: list[DefaultReplayBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_replay_bundle_store() -> DefaultReplayBundleStore:
    return MemoryDefaultReplayBundleStore(items={}, order=[])


@dataclass
class CachedDefaultReplayBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultReplayBundleStore
    entries: dict[str, DefaultReplayBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultReplayBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultReplayBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultReplayBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultReplayBundle]:
        return self.inner.list()


def new_cached_default_replay_bundle_store(
    inner: MemoryDefaultReplayBundleStore,
    ttl: int,
    clock: Clock,
) -> DefaultReplayBundleStore:
    return CachedDefaultReplayBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultReplayBundleQuery:
    """Selects default replay bundles. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultReplayBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultReplayBundle]) -> list[DefaultReplayBundle]:
        matched: list[DefaultReplayBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_replay_bundles(
    store: DefaultReplayBundleStore,
    query: DefaultReplayBundleQuery,
) -> list[DefaultReplayBundle]:
    return query.apply(store.list())


class DefaultReplayBundleFactor(Protocol):
    """One step of the default replay bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultReplayBundle, value: float) -> float: ...


@dataclass
class PercentDefaultReplayBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultReplayBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultReplayBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultReplayBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultReplayBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultReplayBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameDefaultReplayBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultReplayBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultReplayBundleMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: DefaultReplayBundle, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class DefaultReplayBundleEngine:
    """Runs the default replay bundle steps in order and keeps a trace of each."""

    steps: list[DefaultReplayBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultReplayBundle) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[DefaultReplayBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_replay_bundle_engine(flags: Registry) -> DefaultReplayBundleEngine:
    return DefaultReplayBundleEngine(
        steps=[PercentDefaultReplayBundleAdjuster(percent=21.0), FlaggedDefaultReplayBundleAdjuster(flags=flags, flag="default-replay-bundle-fallback", percent=3.3), TieredDefaultReplayBundleAdjuster(bounds=[7334.0, 7697.0, 8708.0, 9821.0], rates=[0.82, 0.91, 0.95, 0.93]), NameDefaultReplayBundleAdjuster(factors={"west": 0.85, "online": 0.99, "retail": 0.95}), DefaultReplayBundleMaximumOffsetAdjuster(weight=0.2)],
        trace=[],
        floor=1.5,
        ceiling=25537.1,
    )


@dataclass
class DefaultReplayBundleReport:
    """Totals of default replay bundles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_default_replay_bundle_report(
    title: str,
    items: list[DefaultReplayBundle],
    clock: Clock,
) -> DefaultReplayBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultReplayBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultReplayBundleManager:
    """Moves default replay bundles through their life cycle and keeps a journal of what it did."""

    store: DefaultReplayBundleStore
    validator: DefaultReplayBundleValidator
    clock: Clock
    journal: list[str]
    engine: DefaultReplayBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default replay bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultReplayBundleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default replay bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultReplayBundleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default replay bundle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_default_replay_bundle_manager(
    store: DefaultReplayBundleStore,
    clock: Clock,
    flags: Registry,
) -> DefaultReplayBundleManager:
    return DefaultReplayBundleManager(
        store=store,
        validator=default_default_replay_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_default_replay_bundle_engine(flags),
    )


def normalize_default_replay_bundle_code(code: str) -> str:
    """Puts a default replay bundle code in its canonical DRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DRB-"):
        return clean
    return f"DRB-{clean.replace(' ', '-')}"


def merge_default_replay_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_replay_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-replay-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
