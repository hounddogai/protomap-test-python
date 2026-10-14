"""Regional consent variances: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.profile.global_retention_cycle import global_retention_cycle_weight
from acme_data.domains.governance.retention.profile.weighted_retention_profile import WeightedRetentionProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalConsentVarianceStatus(StrEnum):
    """Where a regional consent variance is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalConsentVariance:
    """One regional consent variance, with what the planners need to act on it."""

    code: str
    title: str
    timezone: str
    cost: float
    schema_version: int
    amount: float
    version: int
    owner_team: str
    status: RegionalConsentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalConsentVarianceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalConsentVarianceStatus) -> bool:
        match self.status:
            case RegionalConsentVarianceStatus.NEW:
                match next_:
                    case RegionalConsentVarianceStatus.DONE:
                        return True
                return False
            case RegionalConsentVarianceStatus.QUEUED:
                return next_ == RegionalConsentVarianceStatus.RUNNING or next_ == RegionalConsentVarianceStatus.FAILED
            case RegionalConsentVarianceStatus.RUNNING:
                match next_:
                    case RegionalConsentVarianceStatus.FAILED:
                        return True
                return False
            case RegionalConsentVarianceStatus.DONE:
                match next_:
                    case RegionalConsentVarianceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalConsentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional consent variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.schema_version) + self.amount, 2)

    def copy(self) -> RegionalConsentVariance:
        return RegionalConsentVariance(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            cost=self.cost,
            schema_version=self.schema_version,
            amount=self.amount,
            version=self.version,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_consent_variance(code: str, title: str) -> RegionalConsentVariance:
    """Starts a regional consent variance in status new."""
    return RegionalConsentVariance(
        code=code,
        title=title,
        timezone="",
        cost=0.0,
        schema_version=0,
        amount=0.0,
        version=0,
        owner_team="",
        status=RegionalConsentVarianceStatus.NEW,
    )


class RegionalConsentVarianceRule(Protocol):
    """A rule a regional consent variance must pass. Check returns its problems, or none."""

    def check(self, item: RegionalConsentVariance) -> list[str]: ...


@dataclass
class RegionalConsentVarianceAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: RegionalConsentVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is duplicated"]
        return []


@dataclass
class RegionalConsentVarianceOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RegionalConsentVariance) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalConsentVarianceRequiredOwnerTeamRule:
    message: str

    def check(self, item: RegionalConsentVariance) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsentVarianceCostRangeRule:
    min: float
    max: float

    def check(self, item: RegionalConsentVariance) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalConsentVarianceRequiredCodeRule:
    message: str

    def check(self, item: RegionalConsentVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalConsentVarianceValidator:
    """Runs every rule of a regional consent variance."""

    rules: list[RegionalConsentVarianceRule]

    def validate(self, item: RegionalConsentVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalConsentVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalConsentVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_consent_variance_validator() -> RegionalConsentVarianceValidator:
    return RegionalConsentVarianceValidator(
        rules=[RegionalConsentVarianceAllowedOwnerTeamRule(allowed=["pending"]), RegionalConsentVarianceOwnerTeamLengthRule(max_length=3600), RegionalConsentVarianceRequiredOwnerTeamRule(message="regional consent variance needs an entry"), RegionalConsentVarianceCostRangeRule(min=1.5, max=2293.7), RegionalConsentVarianceRequiredCodeRule(message="regional consent variance needs an entry")],
    )


class RegionalConsentVarianceStore(Protocol):
    """Keeps regional consent variances by code."""

    def find(self, code: str) -> RegionalConsentVariance | None: ...

    def save(self, item: RegionalConsentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalConsentVariance]: ...


@dataclass
class MemoryRegionalConsentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalConsentVariance]
    order: list[str]

    def find(self, code: str) -> RegionalConsentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalConsentVariance) -> None:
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

    def list(self) -> list[RegionalConsentVariance]:
        out: list[RegionalConsentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_consent_variance_store() -> RegionalConsentVarianceStore:
    return MemoryRegionalConsentVarianceStore(items={}, order=[])


@dataclass
class CachedRegionalConsentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalConsentVarianceStore
    entries: dict[str, RegionalConsentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalConsentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalConsentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalConsentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalConsentVariance]:
        return self.inner.list()


def new_cached_regional_consent_variance_store(
    inner: MemoryRegionalConsentVarianceStore,
    ttl: int,
    clock: Clock,
) -> RegionalConsentVarianceStore:
    return CachedRegionalConsentVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalConsentVarianceQuery:
    """Selects regional consent variances. Empty fields match all."""

    owner_team: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalConsentVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalConsentVariance]) -> list[RegionalConsentVariance]:
        matched: list[RegionalConsentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_consent_variances(
    store: RegionalConsentVarianceStore,
    query: RegionalConsentVarianceQuery,
) -> list[RegionalConsentVariance]:
    return query.apply(store.list())


class RegionalConsentVarianceFactor(Protocol):
    """One step of the regional consent variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalConsentVariance, value: float) -> float: ...


@dataclass
class FlaggedRegionalConsentVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalConsentVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalConsentVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalConsentVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalConsentVarianceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalConsentVariance, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRegionalConsentVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalConsentVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRegionalConsentVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalConsentVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalConsentVarianceEngine:
    """Runs the regional consent variance steps in order and keeps a trace of each."""

    steps: list[RegionalConsentVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalConsentVariance) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[RegionalConsentVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_consent_variance_engine(flags: Registry) -> RegionalConsentVarianceEngine:
    return RegionalConsentVarianceEngine(
        steps=[FlaggedRegionalConsentVarianceAdjuster(flags=flags, flag="regional-consent-variance-regional", percent=-3.7), TieredRegionalConsentVarianceAdjuster(bounds=[1214.0, 1599.0, 2975.0], rates=[0.98, 0.8, 0.89]), MinimumRegionalConsentVarianceAdjuster(minimum=0.2), CapRegionalConsentVarianceAdjuster(cap=8540.0), RoundingRegionalConsentVarianceAdjuster(step=0.25)],
        trace=[],
        floor=2.0,
        ceiling=55489.0,
    )


@dataclass
class RegionalConsentVarianceReport:
    """Totals of regional consent variances by owner team."""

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


def build_regional_consent_variance_report(
    title: str,
    items: list[RegionalConsentVariance],
    clock: Clock,
) -> RegionalConsentVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalConsentVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalConsentVarianceService:
    """Moves regional consent variances through their life cycle and keeps a journal of what it did."""

    store: RegionalConsentVarianceStore
    validator: RegionalConsentVarianceValidator
    clock: Clock
    journal: list[str]
    engine: RegionalConsentVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalConsentVarianceStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalConsentVarianceStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional consent variance {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_regional_consent_variance_service(
    store: RegionalConsentVarianceStore,
    clock: Clock,
    flags: Registry,
) -> RegionalConsentVarianceService:
    return RegionalConsentVarianceService(
        store=store,
        validator=default_regional_consent_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_consent_variance_engine(flags),
    )


def classify_regional_consent_variance(score: float) -> str:
    """Names the band a regional consent variance score falls in."""
    if score < 12.7:
        return "minimal"
    if score < 40.1:
        return "low"
    if score < 54.6:
        return "elevated"
    if score < 65.1:
        return "watch"
    return "high"


def regional_consent_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_consent_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_retention_profiles_for_variance(items: list[WeightedRetentionProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_regional_consent_variances_from_profile(
    items: list[WeightedRetentionProfile],
) -> list[RegionalConsentVariance]:
    out: list[RegionalConsentVariance] = []
    for item in items:
        derived = new_regional_consent_variance(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_regional_consent_variance(item: RegionalConsentVariance) -> float:
    return global_retention_cycle_weight(4, True)
