"""Strict variant manifests: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.digest.analysis_record import AnalysisRecord
from acme_data.domains.experimentation.analysis.digest.analysis_target import analysis_target_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictVariantManifestStatus(StrEnum):
    """Where a strict variant manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictVariantManifest:
    """A strict variant manifest as the variant team keeps it."""

    code: str
    title: str
    attempts: int
    channel: str
    dataset_id: str
    job_id: str
    unit: str
    name: str
    status: StrictVariantManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictVariantManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictVariantManifestStatus) -> bool:
        match self.status:
            case StrictVariantManifestStatus.OPEN:
                return next_ == StrictVariantManifestStatus.REOPENED
            case StrictVariantManifestStatus.IN_REVIEW:
                match next_:
                    case StrictVariantManifestStatus.REOPENED | StrictVariantManifestStatus.ARCHIVED:
                        return True
                return False
            case StrictVariantManifestStatus.RESOLVED:
                match next_:
                    case StrictVariantManifestStatus.ARCHIVED:
                        return True
                return False
            case StrictVariantManifestStatus.REOPENED:
                return next_ == StrictVariantManifestStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictVariantManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict variant manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict variant manifest'} {self.code}"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> StrictVariantManifest:
        return StrictVariantManifest(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            channel=self.channel,
            dataset_id=self.dataset_id,
            job_id=self.job_id,
            unit=self.unit,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_variant_manifest(code: str, title: str) -> StrictVariantManifest:
    """Starts a strict variant manifest in status open."""
    return StrictVariantManifest(
        code=code,
        title=title,
        attempts=0,
        channel="",
        dataset_id="",
        job_id="",
        unit="",
        name="",
        status=StrictVariantManifestStatus.OPEN,
    )


class StrictVariantManifestRule(Protocol):
    """A rule a strict variant manifest must pass. Check returns its problems, or none."""

    def check(self, item: StrictVariantManifest) -> list[str]: ...


@dataclass
class StrictVariantManifestTitleLengthRule:
    max_length: int

    def check(self, item: StrictVariantManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictVariantManifestDatasetIdLengthRule:
    max_length: int

    def check(self, item: StrictVariantManifest) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictVariantManifestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: StrictVariantManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class StrictVariantManifestRequiredTitleRule:
    message: str

    def check(self, item: StrictVariantManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantManifestRequiredCodeRule:
    message: str

    def check(self, item: StrictVariantManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantManifestRequiredChannelRule:
    message: str

    def check(self, item: StrictVariantManifest) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictVariantManifestValidator:
    """Runs every rule of a strict variant manifest."""

    rules: list[StrictVariantManifestRule]

    def validate(self, item: StrictVariantManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictVariantManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictVariantManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_variant_manifest_validator() -> StrictVariantManifestValidator:
    return StrictVariantManifestValidator(
        rules=[StrictVariantManifestTitleLengthRule(max_length=80), StrictVariantManifestDatasetIdLengthRule(max_length=1000), StrictVariantManifestAllowedTitleRule(allowed=["adaptive", "regional", "tiered"]), StrictVariantManifestRequiredTitleRule(message="strict variant manifest needs this field"), StrictVariantManifestRequiredCodeRule(message="strict variant manifest needs an entry"), StrictVariantManifestRequiredChannelRule(message="strict variant manifest needs a value")],
    )


class StrictVariantManifestStore(Protocol):
    """Keeps strict variant manifests by code."""

    def find(self, code: str) -> StrictVariantManifest | None: ...

    def save(self, item: StrictVariantManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictVariantManifest]: ...


@dataclass
class MemoryStrictVariantManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictVariantManifest]
    order: list[str]

    def find(self, code: str) -> StrictVariantManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictVariantManifest) -> None:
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

    def list(self) -> list[StrictVariantManifest]:
        out: list[StrictVariantManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_variant_manifest_store() -> StrictVariantManifestStore:
    return MemoryStrictVariantManifestStore(items={}, order=[])


@dataclass
class CachedStrictVariantManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictVariantManifestStore
    entries: dict[str, StrictVariantManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictVariantManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictVariantManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictVariantManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictVariantManifest]:
        return self.inner.list()


def new_cached_strict_variant_manifest_store(
    inner: MemoryStrictVariantManifestStore,
    ttl: int,
    clock: Clock,
) -> StrictVariantManifestStore:
    return CachedStrictVariantManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictVariantManifestQuery:
    """Selects strict variant manifests. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictVariantManifest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictVariantManifest]) -> list[StrictVariantManifest]:
        matched: list[StrictVariantManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_variant_manifests(
    store: StrictVariantManifestStore,
    query: StrictVariantManifestQuery,
) -> list[StrictVariantManifest]:
    return query.apply(store.list())


class StrictVariantManifestAdjuster(Protocol):
    """One step of the strict variant manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictVariantManifest, value: float) -> float: ...


@dataclass
class RoundingStrictVariantManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictVariantManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictVariantManifestAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: StrictVariantManifest, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class MinimumStrictVariantManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictVariantManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictVariantManifestEngine:
    """Runs the strict variant manifest steps in order and keeps a trace of each."""

    steps: list[StrictVariantManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictVariantManifest) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[StrictVariantManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_variant_manifest_engine() -> StrictVariantManifestEngine:
    return StrictVariantManifestEngine(
        steps=[RoundingStrictVariantManifestAdjuster(step=0.05), StrictVariantManifestAttemptsOffsetAdjuster(weight=0.52), MinimumStrictVariantManifestAdjuster(minimum=29.7)],
        trace=[],
        floor=1.6,
        ceiling=36422.9,
    )


@dataclass
class StrictVariantManifestReport:
    """Totals of strict variant manifests by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_strict_variant_manifest_report(
    title: str,
    items: list[StrictVariantManifest],
    clock: Clock,
) -> StrictVariantManifestReport:
    groups: dict[str, list[StrictVariantManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictVariantManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StrictVariantManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictVariantManifestService:
    """Moves strict variant manifests through their life cycle and keeps a journal of what it did."""

    store: StrictVariantManifestStore
    validator: StrictVariantManifestValidator
    clock: Clock
    journal: list[str]
    engine: StrictVariantManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict variant manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictVariantManifestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict variant manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictVariantManifestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict variant manifest {code} not found")
        result = self.engine.run(item)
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


def new_strict_variant_manifest_service(
    store: StrictVariantManifestStore,
    clock: Clock,
) -> StrictVariantManifestService:
    return StrictVariantManifestService(
        store=store,
        validator=default_strict_variant_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_variant_manifest_engine(),
    )


def normalize_strict_variant_manifest_code(code: str) -> str:
    """Puts a strict variant manifest code in its canonical SVM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SVM-"):
        return clean
    return f"SVM-{clean.replace(' ', '-')}"


def probe_strict_variant_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-variant-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_variant_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_analysis_records_for_manifest(items: list[AnalysisRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_strict_variant_manifests_from_record(items: list[AnalysisRecord]) -> list[StrictVariantManifest]:
    out: list[StrictVariantManifest] = []
    for item in items:
        derived = new_strict_variant_manifest(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_strict_variant_manifest(item: StrictVariantManifest) -> str:
    return analysis_target_bucket(item.measured_value())
