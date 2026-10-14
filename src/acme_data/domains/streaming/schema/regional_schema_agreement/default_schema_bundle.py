"""Default schema bundles: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_manifest.manual_consumer_lag_policy import (
    manual_consumer_lag_policy_weight,
)
from acme_data.domains.streaming.consumer_lag.lag_manifest.seasonal_consumer_lag_manifest import (
    SeasonalConsumerLagManifest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultSchemaBundleStatus(StrEnum):
    """Where a default schema bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultSchemaBundle:
    """A default schema bundle. Its code is unique within a tenant."""

    code: str
    title: str
    job_id: str
    sample_rate: float
    watermark: int
    capacity: int
    label: str
    owner_id: str
    duration_minutes: int
    status: DefaultSchemaBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSchemaBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultSchemaBundleStatus) -> bool:
        match self.status:
            case DefaultSchemaBundleStatus.CREATED:
                match next_:
                    case DefaultSchemaBundleStatus.RETIRED:
                        return True
                return False
            case DefaultSchemaBundleStatus.VALIDATED:
                return next_ == DefaultSchemaBundleStatus.PUBLISHED
            case DefaultSchemaBundleStatus.PUBLISHED:
                match next_:
                    case DefaultSchemaBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultSchemaBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default schema bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default schema bundle'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.watermark) * float(self.capacity), 2)

    def copy(self) -> DefaultSchemaBundle:
        return DefaultSchemaBundle(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            watermark=self.watermark,
            capacity=self.capacity,
            label=self.label,
            owner_id=self.owner_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_schema_bundle(code: str, title: str) -> DefaultSchemaBundle:
    """Starts a default schema bundle in status created."""
    return DefaultSchemaBundle(
        code=code,
        title=title,
        job_id="",
        sample_rate=0.0,
        watermark=0,
        capacity=0,
        label="",
        owner_id="",
        duration_minutes=0,
        status=DefaultSchemaBundleStatus.CREATED,
    )


class DefaultSchemaBundleRule(Protocol):
    """A rule a default schema bundle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSchemaBundle) -> list[str]: ...


@dataclass
class DefaultSchemaBundleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: DefaultSchemaBundle) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSchemaBundleWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: DefaultSchemaBundle) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class DefaultSchemaBundleJobIdLengthRule:
    max_length: int

    def check(self, item: DefaultSchemaBundle) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSchemaBundleLabelLengthRule:
    max_length: int

    def check(self, item: DefaultSchemaBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSchemaBundleValidator:
    """Runs every rule of a default schema bundle."""

    rules: list[DefaultSchemaBundleRule]

    def validate(self, item: DefaultSchemaBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSchemaBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSchemaBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_schema_bundle_validator() -> DefaultSchemaBundleValidator:
    return DefaultSchemaBundleValidator(
        rules=[DefaultSchemaBundleSampleRateRangeRule(min=3.4, max=3623.7), DefaultSchemaBundleWatermarkRangeRule(min=16, max=255), DefaultSchemaBundleJobIdLengthRule(max_length=64), DefaultSchemaBundleLabelLengthRule(max_length=86400)],
    )


class DefaultSchemaBundleStore(Protocol):
    """Keeps default schema bundles by code."""

    def find(self, code: str) -> DefaultSchemaBundle | None: ...

    def save(self, item: DefaultSchemaBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultSchemaBundle]: ...


@dataclass
class MemoryDefaultSchemaBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultSchemaBundle]
    order: list[str]

    def find(self, code: str) -> DefaultSchemaBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultSchemaBundle) -> None:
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

    def list(self) -> list[DefaultSchemaBundle]:
        out: list[DefaultSchemaBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_schema_bundle_store() -> DefaultSchemaBundleStore:
    return MemoryDefaultSchemaBundleStore(items={}, order=[])


@dataclass
class CachedDefaultSchemaBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultSchemaBundleStore
    entries: dict[str, DefaultSchemaBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultSchemaBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultSchemaBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultSchemaBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultSchemaBundle]:
        return self.inner.list()


def new_cached_default_schema_bundle_store(
    inner: MemoryDefaultSchemaBundleStore,
    ttl: int,
    clock: Clock,
) -> DefaultSchemaBundleStore:
    return CachedDefaultSchemaBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultSchemaBundleQuery:
    """Selects default schema bundles. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultSchemaBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultSchemaBundle]) -> list[DefaultSchemaBundle]:
        matched: list[DefaultSchemaBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_schema_bundles(
    store: DefaultSchemaBundleStore,
    query: DefaultSchemaBundleQuery,
) -> list[DefaultSchemaBundle]:
    return query.apply(store.list())


class DefaultSchemaBundleStep(Protocol):
    """One step of the default schema bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSchemaBundle, value: float) -> float: ...


@dataclass
class TieredDefaultSchemaBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultSchemaBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDefaultSchemaBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultSchemaBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentDefaultSchemaBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultSchemaBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultSchemaBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultSchemaBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultSchemaBundleWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: DefaultSchemaBundle, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class DefaultSchemaBundleEngine:
    """Runs the default schema bundle steps in order and keeps a trace of each."""

    steps: list[DefaultSchemaBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultSchemaBundle) -> float:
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

    def evaluate_all(self, items: list[DefaultSchemaBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_schema_bundle_engine(flags: Registry) -> DefaultSchemaBundleEngine:
    return DefaultSchemaBundleEngine(
        steps=[TieredDefaultSchemaBundleAdjuster(bounds=[769.0, 2192.0, 7758.0, 8115.0], rates=[0.84, 0.84, 1.0, 0.86]), FlaggedDefaultSchemaBundleAdjuster(flags=flags, flag="default-schema-bundle-legacy", percent=4.6), PercentDefaultSchemaBundleAdjuster(percent=1.1), RoundingDefaultSchemaBundleAdjuster(step=0.1), DefaultSchemaBundleWatermarkOffsetAdjuster(weight=0.29)],
        trace=[],
        floor=3.3,
        ceiling=88847.3,
    )


@dataclass
class DefaultSchemaBundleView:
    """How screens and exports show a default schema bundle."""

    code: str
    title: str
    job_id: str
    sample_rate: str
    watermark_text: str
    capacity_text: str
    label_text: str
    owner_id: str
    duration_minutes: str
    status_label: str


def to_default_schema_bundle_view(item: DefaultSchemaBundle) -> DefaultSchemaBundleView:
    return DefaultSchemaBundleView(
        code=item.code,
        title=truncate(item.title, 120),
        job_id=item.job_id,
        sample_rate=format(item.sample_rate, ".2f"),
        watermark_text=str(item.watermark),
        capacity_text=str(item.capacity),
        label_text=item.label,
        owner_id=truncate(item.owner_id, 40),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_default_schema_bundle_views(items: list[DefaultSchemaBundle]) -> list[DefaultSchemaBundleView]:
    views: list[DefaultSchemaBundleView] = []
    for item in items:
        views.append(to_default_schema_bundle_view(item))
    return views


def sum_default_schema_bundle_view(view: DefaultSchemaBundleView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_watermark = int(view.watermark_text)
    parsed_capacity = int(view.capacity_text)
    return parsed_sample_rate + float(parsed_watermark) + float(parsed_capacity)


@dataclass
class DefaultSchemaBundleReport:
    """Totals of default schema bundles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_schema_bundle_report(
    title: str,
    items: list[DefaultSchemaBundle],
    clock: Clock,
) -> DefaultSchemaBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultSchemaBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultSchemaBundleService:
    """Moves default schema bundles through their life cycle and keeps a journal of what it did."""

    store: DefaultSchemaBundleStore
    validator: DefaultSchemaBundleValidator
    clock: Clock
    journal: list[str]
    engine: DefaultSchemaBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultSchemaBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultSchemaBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default schema bundle {code} not found")
        result = self.engine.price(item)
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


def new_default_schema_bundle_service(
    store: DefaultSchemaBundleStore,
    clock: Clock,
    flags: Registry,
) -> DefaultSchemaBundleService:
    return DefaultSchemaBundleService(
        store=store,
        validator=default_default_schema_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_default_schema_bundle_engine(flags),
    )


def default_schema_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9117.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9117.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_schema_bundle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_default_schema_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-schema-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_seasonal_consumer_lag_manifests_for_bundle(
    items: list[SeasonalConsumerLagManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_default_schema_bundles_from_manifest(
    items: list[SeasonalConsumerLagManifest],
) -> list[DefaultSchemaBundle]:
    out: list[DefaultSchemaBundle] = []
    for item in items:
        derived = new_default_schema_bundle(item.code + "-next", item.label())
        out.append(derived)
    return out


def classify_default_schema_bundle(item: DefaultSchemaBundle) -> float:
    return manual_consumer_lag_policy_weight(2, True)
