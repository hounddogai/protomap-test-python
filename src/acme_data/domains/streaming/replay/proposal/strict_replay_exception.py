"""Strict replay exceptions: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.plan_profile.legacy_partition_plan_profile import (
    classify_legacy_partition_plan_profile,
)
from acme_data.domains.streaming.partition_plan.plan_profile.strict_partition_plan_threshold import (
    StrictPartitionPlanThreshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictReplayExceptionStatus(StrEnum):
    """Where a strict replay exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictReplayException:
    """One strict replay exception, with what the planners need to act on it."""

    code: str
    label: str
    country: str
    drift: float
    region: str
    cost: float
    schema_version: int
    status: StrictReplayExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictReplayExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictReplayExceptionStatus) -> bool:
        match self.status:
            case StrictReplayExceptionStatus.PROPOSED:
                return next_ == StrictReplayExceptionStatus.APPROVED or next_ == StrictReplayExceptionStatus.WITHDRAWN
            case StrictReplayExceptionStatus.APPROVED:
                match next_:
                    case StrictReplayExceptionStatus.REJECTED | StrictReplayExceptionStatus.WITHDRAWN:
                        return True
                return False
            case StrictReplayExceptionStatus.REJECTED:
                return next_ == StrictReplayExceptionStatus.WITHDRAWN
        return False

    def move_to(self, next_: StrictReplayExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict replay exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_load(self) -> float:
        return round(float(self.schema_version) * self.drift, 2)

    def copy(self) -> StrictReplayException:
        return StrictReplayException(
            code=self.code,
            label=self.label,
            country=self.country,
            drift=self.drift,
            region=self.region,
            cost=self.cost,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_strict_replay_exception(code: str, label: str) -> StrictReplayException:
    """Starts a strict replay exception in status proposed."""
    return StrictReplayException(
        code=code,
        label=label,
        country="",
        drift=0.0,
        region="",
        cost=0.0,
        schema_version=0,
        status=StrictReplayExceptionStatus.PROPOSED,
    )


class StrictReplayExceptionRule(Protocol):
    """A rule a strict replay exception must pass. Check returns its problems, or none."""

    def check(self, item: StrictReplayException) -> list[str]: ...


@dataclass
class StrictReplayExceptionSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: StrictReplayException) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class StrictReplayExceptionCodePrefixRule:
    prefix: str

    def check(self, item: StrictReplayException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictReplayExceptionCostRangeRule:
    min: float
    max: float

    def check(self, item: StrictReplayException) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class StrictReplayExceptionRequiredRegionRule:
    message: str

    def check(self, item: StrictReplayException) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictReplayExceptionRegionLengthRule:
    max_length: int

    def check(self, item: StrictReplayException) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictReplayExceptionValidator:
    """Runs every rule of a strict replay exception."""

    rules: list[StrictReplayExceptionRule]

    def validate(self, item: StrictReplayException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictReplayException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictReplayException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_replay_exception_validator() -> StrictReplayExceptionValidator:
    return StrictReplayExceptionValidator(
        rules=[StrictReplayExceptionSchemaVersionRangeRule(min=80, max=255), StrictReplayExceptionCodePrefixRule(prefix="X"), StrictReplayExceptionCostRangeRule(min=9.5, max=568.7), StrictReplayExceptionRequiredRegionRule(message="strict replay exception needs a value"), StrictReplayExceptionRegionLengthRule(max_length=120)],
    )


class StrictReplayExceptionStore(Protocol):
    """Keeps strict replay exceptions by code."""

    def find(self, code: str) -> StrictReplayException | None: ...

    def save(self, item: StrictReplayException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictReplayException]: ...


@dataclass
class MemoryStrictReplayExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictReplayException]
    order: list[str]

    def find(self, code: str) -> StrictReplayException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictReplayException) -> None:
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

    def list(self) -> list[StrictReplayException]:
        out: list[StrictReplayException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_replay_exception_store() -> StrictReplayExceptionStore:
    return MemoryStrictReplayExceptionStore(items={}, order=[])


@dataclass
class CachedStrictReplayExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictReplayExceptionStore
    entries: dict[str, StrictReplayException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictReplayException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictReplayException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictReplayException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictReplayException]:
        return self.inner.list()


def new_cached_strict_replay_exception_store(
    inner: MemoryStrictReplayExceptionStore,
    ttl: int,
    clock: Clock,
) -> StrictReplayExceptionStore:
    return CachedStrictReplayExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictReplayExceptionQuery:
    """Selects strict replay exceptions. Empty fields match all."""

    country: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictReplayException) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictReplayException]) -> list[StrictReplayException]:
        matched: list[StrictReplayException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_replay_exceptions(
    store: StrictReplayExceptionStore,
    query: StrictReplayExceptionQuery,
) -> list[StrictReplayException]:
    return query.apply(store.list())


class StrictReplayExceptionStep(Protocol):
    """One step of the strict replay exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictReplayException, value: float) -> float: ...


@dataclass
class TieredStrictReplayExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictReplayException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStrictReplayExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictReplayException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStrictReplayExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictReplayException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictReplayExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictReplayException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictReplayExceptionDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: StrictReplayException, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class PercentStrictReplayExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictReplayException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictReplayExceptionEngine:
    """Runs the strict replay exception steps in order and keeps a trace of each."""

    steps: list[StrictReplayExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictReplayException) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[StrictReplayException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_replay_exception_engine(flags: Registry) -> StrictReplayExceptionEngine:
    return StrictReplayExceptionEngine(
        steps=[TieredStrictReplayExceptionAdjuster(bounds=[5058.0, 5784.0, 7463.0], rates=[1.01, 0.92, 0.89]), CapStrictReplayExceptionAdjuster(cap=7926.0), RoundingStrictReplayExceptionAdjuster(step=0.25), FlaggedStrictReplayExceptionAdjuster(flags=flags, flag="strict-replay-exception-scheduled", percent=-1.8), StrictReplayExceptionDriftOffsetAdjuster(weight=0.96), PercentStrictReplayExceptionAdjuster(percent=-21.5)],
        trace=[],
        floor=0.4,
        ceiling=67599.1,
    )


@dataclass
class StrictReplayExceptionView:
    """How screens and exports show a strict replay exception."""

    code_text: str
    label: str
    country: str
    drift_text: str
    region: str
    cost_text: str
    schema_version: str
    status_label: str


def to_strict_replay_exception_view(item: StrictReplayException) -> StrictReplayExceptionView:
    return StrictReplayExceptionView(
        code_text=item.code,
        label=item.label,
        country=truncate(item.country, 120),
        drift_text=format(item.drift, ".2f"),
        region=truncate(item.region, 80),
        cost_text=format(item.cost, ".2f"),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_strict_replay_exception_views(items: list[StrictReplayException]) -> list[StrictReplayExceptionView]:
    views: list[StrictReplayExceptionView] = []
    for item in items:
        views.append(to_strict_replay_exception_view(item))
    return views


def sum_strict_replay_exception_view(view: StrictReplayExceptionView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_cost = float(view.cost_text)
    parsed_schema_version = int(view.schema_version)
    return parsed_drift + parsed_cost + float(parsed_schema_version)


@dataclass
class StrictReplayExceptionReport:
    """Totals of strict replay exceptions by country."""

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


def build_strict_replay_exception_report(
    title: str,
    items: list[StrictReplayException],
    clock: Clock,
) -> StrictReplayExceptionReport:
    groups: dict[str, list[StrictReplayException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictReplayException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return StrictReplayExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictReplayExceptionService:
    """Moves strict replay exceptions through their life cycle and keeps a journal of what it did."""

    store: StrictReplayExceptionStore
    validator: StrictReplayExceptionValidator
    clock: Clock
    journal: list[str]
    engine: StrictReplayExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict replay exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictReplayExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict replay exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictReplayExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict replay exception {code} not found")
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


def new_strict_replay_exception_service(
    store: StrictReplayExceptionStore,
    clock: Clock,
    flags: Registry,
) -> StrictReplayExceptionService:
    return StrictReplayExceptionService(
        store=store,
        validator=default_strict_replay_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_replay_exception_engine(flags),
    )


def merge_strict_replay_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_replay_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 353.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 353.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_partition_plan_thresholds_for_exception(
    items: list[StrictPartitionPlanThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_strict_replay_exceptions_from_threshold(
    items: list[StrictPartitionPlanThreshold],
) -> list[StrictReplayException]:
    out: list[StrictReplayException] = []
    for item in items:
        derived = new_strict_replay_exception(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_strict_replay_exception(item: StrictReplayException) -> str:
    return classify_legacy_partition_plan_profile(item.net_load())
