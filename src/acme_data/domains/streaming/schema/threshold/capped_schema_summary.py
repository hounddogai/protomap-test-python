"""Capped schema summaries: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedSchemaSummaryStatus(StrEnum):
    """Where a capped schema summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedSchemaSummary:
    """One capped schema summary, with what the planners need to act on it."""

    code: str
    name: str
    country: str
    feature_name: str
    revision: int
    discount: float
    status: CappedSchemaSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSchemaSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedSchemaSummaryStatus) -> bool:
        match self.status:
            case CappedSchemaSummaryStatus.PROPOSED:
                return next_ == CappedSchemaSummaryStatus.APPROVED
            case CappedSchemaSummaryStatus.APPROVED:
                match next_:
                    case CappedSchemaSummaryStatus.REJECTED | CappedSchemaSummaryStatus.WITHDRAWN:
                        return True
                return False
            case CappedSchemaSummaryStatus.REJECTED:
                return next_ == CappedSchemaSummaryStatus.WITHDRAWN
        return False

    def move_to(self, next_: CappedSchemaSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped schema summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.revision) * self.discount, 2)

    def copy(self) -> CappedSchemaSummary:
        return CappedSchemaSummary(
            code=self.code,
            name=self.name,
            country=self.country,
            feature_name=self.feature_name,
            revision=self.revision,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_schema_summary(code: str, name: str) -> CappedSchemaSummary:
    """Starts a capped schema summary in status proposed."""
    return CappedSchemaSummary(
        code=code,
        name=name,
        country="",
        feature_name="",
        revision=0,
        discount=0.0,
        status=CappedSchemaSummaryStatus.PROPOSED,
    )


class CappedSchemaSummaryRule(Protocol):
    """A rule a capped schema summary must pass. Check returns its problems, or none."""

    def check(self, item: CappedSchemaSummary) -> list[str]: ...


@dataclass
class CappedSchemaSummaryRequiredCodeRule:
    message: str

    def check(self, item: CappedSchemaSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSchemaSummaryRequiredFeatureNameRule:
    message: str

    def check(self, item: CappedSchemaSummary) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSchemaSummaryAllowedFeatureNameRule:
    allowed: list[str]

    def check(self, item: CappedSchemaSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.feature_name) in self.allowed:
            return [f"feature name {item.feature_name} is too long"]
        return []


@dataclass
class CappedSchemaSummaryCountryLengthRule:
    max_length: int

    def check(self, item: CappedSchemaSummary) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSchemaSummaryCodePrefixRule:
    prefix: str

    def check(self, item: CappedSchemaSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedSchemaSummaryValidator:
    """Runs every rule of a capped schema summary."""

    rules: list[CappedSchemaSummaryRule]

    def validate(self, item: CappedSchemaSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedSchemaSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedSchemaSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_schema_summary_validator() -> CappedSchemaSummaryValidator:
    return CappedSchemaSummaryValidator(
        rules=[CappedSchemaSummaryRequiredCodeRule(message="capped schema summary needs a value"), CappedSchemaSummaryRequiredFeatureNameRule(message="capped schema summary needs an entry"), CappedSchemaSummaryAllowedFeatureNameRule(allowed=["pending", "global", "seasonal"]), CappedSchemaSummaryCountryLengthRule(max_length=86400), CappedSchemaSummaryCodePrefixRule(prefix="ACM")],
    )


class CappedSchemaSummaryStore(Protocol):
    """Keeps capped schema summaries by code."""

    def find(self, code: str) -> CappedSchemaSummary | None: ...

    def save(self, item: CappedSchemaSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedSchemaSummary]: ...


@dataclass
class MemoryCappedSchemaSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedSchemaSummary]
    order: list[str]

    def find(self, code: str) -> CappedSchemaSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedSchemaSummary) -> None:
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

    def list(self) -> list[CappedSchemaSummary]:
        out: list[CappedSchemaSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_schema_summary_store() -> CappedSchemaSummaryStore:
    return MemoryCappedSchemaSummaryStore(items={}, order=[])


@dataclass
class CachedCappedSchemaSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedSchemaSummaryStore
    entries: dict[str, CappedSchemaSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedSchemaSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedSchemaSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedSchemaSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedSchemaSummary]:
        return self.inner.list()


def new_cached_capped_schema_summary_store(
    inner: MemoryCappedSchemaSummaryStore,
    ttl: int,
    clock: Clock,
) -> CappedSchemaSummaryStore:
    return CachedCappedSchemaSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedSchemaSummaryQuery:
    """Selects capped schema summaries. Empty fields match all."""

    country: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedSchemaSummary) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedSchemaSummary]) -> list[CappedSchemaSummary]:
        matched: list[CappedSchemaSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_schema_summaries(
    store: CappedSchemaSummaryStore,
    query: CappedSchemaSummaryQuery,
) -> list[CappedSchemaSummary]:
    return query.apply(store.list())


class CappedSchemaSummaryStep(Protocol):
    """One step of the capped schema summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedSchemaSummary, value: float) -> float: ...


@dataclass
class FlaggedCappedSchemaSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedSchemaSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedSchemaSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedSchemaSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentCappedSchemaSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedSchemaSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryCappedSchemaSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CappedSchemaSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedSchemaSummaryEngine:
    """Runs the capped schema summary steps in order and keeps a trace of each."""

    steps: list[CappedSchemaSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedSchemaSummary) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedSchemaSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_schema_summary_engine(flags: Registry) -> CappedSchemaSummaryEngine:
    return CappedSchemaSummaryEngine(
        steps=[FlaggedCappedSchemaSummaryAdjuster(flags=flags, flag="capped-schema-summary-legacy", percent=7.5), TieredCappedSchemaSummaryAdjuster(bounds=[2441.0, 2783.0], rates=[0.95, 0.85]), PercentCappedSchemaSummaryAdjuster(percent=-21.8), CountryCappedSchemaSummaryAdjuster(factors={"north": 1.37})],
        trace=[],
        floor=0.3,
        ceiling=74306.8,
    )


@dataclass
class CappedSchemaSummaryReport:
    """Totals of capped schema summaries by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_capped_schema_summary_report(
    title: str,
    items: list[CappedSchemaSummary],
    clock: Clock,
) -> CappedSchemaSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedSchemaSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedSchemaSummaryService:
    """Moves capped schema summaries through their life cycle and keeps a journal of what it did."""

    store: CappedSchemaSummaryStore
    validator: CappedSchemaSummaryValidator
    clock: Clock
    journal: list[str]
    engine: CappedSchemaSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schema summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedSchemaSummaryStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schema summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedSchemaSummaryStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schema summary {code} not found")
        result = self.engine.evaluate(item)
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


def new_capped_schema_summary_service(
    store: CappedSchemaSummaryStore,
    clock: Clock,
    flags: Registry,
) -> CappedSchemaSummaryService:
    return CappedSchemaSummaryService(
        store=store,
        validator=default_capped_schema_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_schema_summary_engine(flags),
    )


def merge_capped_schema_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_capped_schema_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-schema-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_capped_schema_summary(score: float) -> str:
    """Names the band a capped schema summary score falls in."""
    if score < 43.1:
        return "critical"
    if score < 87.3:
        return "low"
    if score < 88.1:
        return "medium"
    return "elevated"
