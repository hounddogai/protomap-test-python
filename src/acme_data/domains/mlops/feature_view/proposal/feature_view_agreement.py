"""Feature view agreements: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewAgreementStatus(StrEnum):
    """Where a feature view agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FeatureViewAgreement:
    """A feature view agreement. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    version: int
    region: str
    name: str
    status: FeatureViewAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewAgreementStatus) -> bool:
        match self.status:
            case FeatureViewAgreementStatus.NEW:
                match next_:
                    case FeatureViewAgreementStatus.FAILED:
                        return True
                return False
            case FeatureViewAgreementStatus.QUEUED:
                return next_ == FeatureViewAgreementStatus.RUNNING
            case FeatureViewAgreementStatus.RUNNING:
                return next_ == FeatureViewAgreementStatus.DONE
            case FeatureViewAgreementStatus.DONE:
                match next_:
                    case FeatureViewAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.bytes_scanned) * float(self.version), 2)

    def copy(self) -> FeatureViewAgreement:
        return FeatureViewAgreement(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            region=self.region,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_feature_view_agreement(code: str, title: str) -> FeatureViewAgreement:
    """Starts a feature view agreement in status new."""
    return FeatureViewAgreement(
        code=code,
        title=title,
        bytes_scanned=0,
        version=0,
        region="",
        name="",
        status=FeatureViewAgreementStatus.NEW,
    )


class FeatureViewAgreementRule(Protocol):
    """A rule a feature view agreement must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewAgreement) -> list[str]: ...


@dataclass
class FeatureViewAgreementRegionLengthRule:
    max_length: int

    def check(self, item: FeatureViewAgreement) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewAgreementCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewAgreementTitleLengthRule:
    max_length: int

    def check(self, item: FeatureViewAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewAgreementVersionRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewAgreement) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewAgreementValidator:
    """Runs every rule of a feature view agreement."""

    rules: list[FeatureViewAgreementRule]

    def validate(self, item: FeatureViewAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_agreement_validator() -> FeatureViewAgreementValidator:
    return FeatureViewAgreementValidator(
        rules=[FeatureViewAgreementRegionLengthRule(max_length=86400), FeatureViewAgreementCodeLengthRule(max_length=120), FeatureViewAgreementTitleLengthRule(max_length=120), FeatureViewAgreementVersionRangeRule(min=64, max=3600)],
    )


class FeatureViewAgreementStore(Protocol):
    """Keeps feature view agreements by code."""

    def find(self, code: str) -> FeatureViewAgreement | None: ...

    def save(self, item: FeatureViewAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewAgreement]: ...


@dataclass
class MemoryFeatureViewAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewAgreement]
    order: list[str]

    def find(self, code: str) -> FeatureViewAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewAgreement) -> None:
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

    def list(self) -> list[FeatureViewAgreement]:
        out: list[FeatureViewAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_agreement_store() -> FeatureViewAgreementStore:
    return MemoryFeatureViewAgreementStore(items={}, order=[])


@dataclass
class CachedFeatureViewAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewAgreementStore
    entries: dict[str, FeatureViewAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewAgreement]:
        return self.inner.list()


def new_cached_feature_view_agreement_store(
    inner: MemoryFeatureViewAgreementStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewAgreementStore:
    return CachedFeatureViewAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewAgreementQuery:
    """Selects feature view agreements. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewAgreement) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewAgreement]) -> list[FeatureViewAgreement]:
        matched: list[FeatureViewAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_agreements(
    store: FeatureViewAgreementStore,
    query: FeatureViewAgreementQuery,
) -> list[FeatureViewAgreement]:
    return query.apply(store.list())


class FeatureViewAgreementAdjuster(Protocol):
    """One step of the feature view agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewAgreement, value: float) -> float: ...


@dataclass
class RegionFeatureViewAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: FeatureViewAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFeatureViewAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFeatureViewAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapFeatureViewAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FeatureViewAgreementEngine:
    """Runs the feature view agreement steps in order and keeps a trace of each."""

    steps: list[FeatureViewAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FeatureViewAgreement) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[FeatureViewAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_feature_view_agreement_engine() -> FeatureViewAgreementEngine:
    return FeatureViewAgreementEngine(
        steps=[RegionFeatureViewAgreementAdjuster(factors={"online": 1.16, "east": 1.36}), TieredFeatureViewAgreementAdjuster(bounds=[7833.0, 9024.0], rates=[0.84, 0.99]), RoundingFeatureViewAgreementAdjuster(step=0.25), CapFeatureViewAgreementAdjuster(cap=7084.0)],
        trace=[],
        floor=0.4,
        ceiling=38627.4,
    )


@dataclass
class FeatureViewAgreementReport:
    """Totals of feature view agreements by region."""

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


def build_feature_view_agreement_report(
    title: str,
    items: list[FeatureViewAgreement],
    clock: Clock,
) -> FeatureViewAgreementReport:
    groups: dict[str, list[FeatureViewAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return FeatureViewAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FeatureViewAgreementDesk:
    """Moves feature view agreements through their life cycle and keeps a journal of what it did."""

    store: FeatureViewAgreementStore
    validator: FeatureViewAgreementValidator
    clock: Clock
    journal: list[str]
    engine: FeatureViewAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewAgreementStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewAgreementStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view agreement {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_feature_view_agreement_desk(store: FeatureViewAgreementStore, clock: Clock) -> FeatureViewAgreementDesk:
    return FeatureViewAgreementDesk(
        store=store,
        validator=default_feature_view_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_feature_view_agreement_engine(),
    )


def probe_feature_view_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def feature_view_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
