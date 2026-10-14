"""Feature view thresholds: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.tier.feature_view_manifest import FeatureViewManifest
from acme_data.domains.mlops.feature_view.tier.feature_view_tier import feature_view_tier_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewThresholdStatus(StrEnum):
    """Where a feature view threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FeatureViewThreshold:
    """One feature view threshold, with what the planners need to act on it."""

    code: str
    title: str
    rate: float
    summary: str
    watermark: int
    dataset_id: str
    version: int
    status: FeatureViewThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewThresholdStatus) -> bool:
        match self.status:
            case FeatureViewThresholdStatus.CREATED:
                match next_:
                    case FeatureViewThresholdStatus.RETIRED:
                        return True
                return False
            case FeatureViewThresholdStatus.VALIDATED:
                match next_:
                    case FeatureViewThresholdStatus.PUBLISHED | FeatureViewThresholdStatus.RETIRED:
                        return True
                return False
            case FeatureViewThresholdStatus.PUBLISHED:
                return next_ == FeatureViewThresholdStatus.RETIRED
        return False

    def move_to(self, next_: FeatureViewThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(float(self.version) * float(self.watermark), 2)

    def copy(self) -> FeatureViewThreshold:
        return FeatureViewThreshold(
            code=self.code,
            title=self.title,
            rate=self.rate,
            summary=self.summary,
            watermark=self.watermark,
            dataset_id=self.dataset_id,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_feature_view_threshold(code: str, title: str) -> FeatureViewThreshold:
    """Starts a feature view threshold in status created."""
    return FeatureViewThreshold(
        code=code,
        title=title,
        rate=0.0,
        summary="",
        watermark=0,
        dataset_id="",
        version=0,
        status=FeatureViewThresholdStatus.CREATED,
    )


class FeatureViewThresholdRule(Protocol):
    """A rule a feature view threshold must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewThreshold) -> list[str]: ...


@dataclass
class FeatureViewThresholdCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewThresholdRateRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewThreshold) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewThresholdWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewThreshold) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewThresholdRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewThresholdRequiredDatasetIdRule:
    message: str

    def check(self, item: FeatureViewThreshold) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewThresholdRequiredSummaryRule:
    message: str

    def check(self, item: FeatureViewThreshold) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewThresholdValidator:
    """Runs every rule of a feature view threshold."""

    rules: list[FeatureViewThresholdRule]

    def validate(self, item: FeatureViewThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_threshold_validator() -> FeatureViewThresholdValidator:
    return FeatureViewThresholdValidator(
        rules=[FeatureViewThresholdCodeLengthRule(max_length=255), FeatureViewThresholdRateRangeRule(min=2.7, max=3027.1), FeatureViewThresholdWatermarkRangeRule(min=32, max=80), FeatureViewThresholdRequiredCodeRule(message="feature view threshold needs this field"), FeatureViewThresholdRequiredDatasetIdRule(message="feature view threshold needs an entry"), FeatureViewThresholdRequiredSummaryRule(message="feature view threshold needs an entry")],
    )


class FeatureViewThresholdStore(Protocol):
    """Keeps feature view thresholds by code."""

    def find(self, code: str) -> FeatureViewThreshold | None: ...

    def save(self, item: FeatureViewThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewThreshold]: ...


@dataclass
class MemoryFeatureViewThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewThreshold]
    order: list[str]

    def find(self, code: str) -> FeatureViewThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewThreshold) -> None:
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

    def list(self) -> list[FeatureViewThreshold]:
        out: list[FeatureViewThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_threshold_store() -> FeatureViewThresholdStore:
    return MemoryFeatureViewThresholdStore(items={}, order=[])


@dataclass
class CachedFeatureViewThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewThresholdStore
    entries: dict[str, FeatureViewThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewThreshold]:
        return self.inner.list()


def new_cached_feature_view_threshold_store(
    inner: MemoryFeatureViewThresholdStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewThresholdStore:
    return CachedFeatureViewThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewThresholdQuery:
    """Selects feature view thresholds. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewThreshold]) -> list[FeatureViewThreshold]:
        matched: list[FeatureViewThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_thresholds(
    store: FeatureViewThresholdStore,
    query: FeatureViewThresholdQuery,
) -> list[FeatureViewThreshold]:
    return query.apply(store.list())


@dataclass
class FeatureViewThresholdReport:
    """Totals of feature view thresholds by title."""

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


def build_feature_view_threshold_report(
    title: str,
    items: list[FeatureViewThreshold],
    clock: Clock,
) -> FeatureViewThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FeatureViewThresholdWorkflow:
    """Moves feature view thresholds through their life cycle and keeps a journal of what it did."""

    store: FeatureViewThresholdStore
    validator: FeatureViewThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewThresholdStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewThresholdStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_feature_view_threshold_workflow(
    store: FeatureViewThresholdStore,
    clock: Clock,
) -> FeatureViewThresholdWorkflow:
    return FeatureViewThresholdWorkflow(
        store=store,
        validator=default_feature_view_threshold_validator(),
        clock=clock,
        journal=[],
    )


def feature_view_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def feature_view_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def feature_view_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_feature_view_manifests_for_threshold(items: list[FeatureViewManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_feature_view_thresholds_from_manifest(items: list[FeatureViewManifest]) -> list[FeatureViewThreshold]:
    out: list[FeatureViewThreshold] = []
    for item in items:
        derived = new_feature_view_threshold(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_feature_view_threshold(item: FeatureViewThreshold) -> str:
    return feature_view_tier_bucket(item.weighted_load())
