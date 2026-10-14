"""Variant manifests: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.variant.exception.variant_rule import variant_rule_bucket
from acme_data.domains.experimentation.variant.exception.variant_summary import VariantSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class VariantManifestStatus(StrEnum):
    """Where a variant manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class VariantManifest:
    """The record of a variant manifest and its current status."""

    code: str
    label: str
    currency: str
    category: str
    weight: float
    watermark: int
    dataset_id: str
    cost: float
    pinned: bool
    status: VariantManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: VariantManifestStatus) -> bool:
        match self.status:
            case VariantManifestStatus.CREATED:
                return next_ == VariantManifestStatus.RETIRED
            case VariantManifestStatus.VALIDATED:
                return next_ == VariantManifestStatus.PUBLISHED
            case VariantManifestStatus.PUBLISHED:
                match next_:
                    case VariantManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(self.weight * float(self.watermark), 2)

    def copy(self) -> VariantManifest:
        return VariantManifest(
            code=self.code,
            label=self.label,
            currency=self.currency,
            category=self.category,
            weight=self.weight,
            watermark=self.watermark,
            dataset_id=self.dataset_id,
            cost=self.cost,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_variant_manifest(code: str, label: str) -> VariantManifest:
    """Starts a variant manifest in status created."""
    return VariantManifest(
        code=code,
        label=label,
        currency="",
        category="",
        weight=0.0,
        watermark=0,
        dataset_id="",
        cost=0.0,
        pinned=False,
        status=VariantManifestStatus.CREATED,
    )


class VariantManifestRule(Protocol):
    """A rule a variant manifest must pass. Check returns its problems, or none."""

    def check(self, item: VariantManifest) -> list[str]: ...


@dataclass
class VariantManifestRequiredCurrencyRule:
    message: str

    def check(self, item: VariantManifest) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantManifestCodeLengthRule:
    max_length: int

    def check(self, item: VariantManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantManifestRequiredLabelRule:
    message: str

    def check(self, item: VariantManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantManifestCategoryLengthRule:
    max_length: int

    def check(self, item: VariantManifest) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantManifestRequiredCodeRule:
    message: str

    def check(self, item: VariantManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantManifestLabelLengthRule:
    max_length: int

    def check(self, item: VariantManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class VariantManifestValidator:
    """Runs every rule of a variant manifest."""

    rules: list[VariantManifestRule]

    def validate(self, item: VariantManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: VariantManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_manifest_validator() -> VariantManifestValidator:
    return VariantManifestValidator(
        rules=[VariantManifestRequiredCurrencyRule(message="variant manifest needs an entry"), VariantManifestCodeLengthRule(max_length=1000), VariantManifestRequiredLabelRule(message="variant manifest needs an entry"), VariantManifestCategoryLengthRule(max_length=64), VariantManifestRequiredCodeRule(message="variant manifest needs an entry"), VariantManifestLabelLengthRule(max_length=1000)],
    )


class VariantManifestStore(Protocol):
    """Keeps variant manifests by code."""

    def find(self, code: str) -> VariantManifest | None: ...

    def save(self, item: VariantManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantManifest]: ...


@dataclass
class MemoryVariantManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantManifest]
    order: list[str]

    def find(self, code: str) -> VariantManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantManifest) -> None:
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

    def list(self) -> list[VariantManifest]:
        out: list[VariantManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_manifest_store() -> VariantManifestStore:
    return MemoryVariantManifestStore(items={}, order=[])


@dataclass
class CachedVariantManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantManifestStore
    entries: dict[str, VariantManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantManifest]:
        return self.inner.list()


def new_cached_variant_manifest_store(
    inner: MemoryVariantManifestStore,
    ttl: int,
    clock: Clock,
) -> VariantManifestStore:
    return CachedVariantManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantManifestQuery:
    """Selects variant manifests. Empty fields match all."""

    category: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantManifest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantManifest]) -> list[VariantManifest]:
        matched: list[VariantManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_manifests(store: VariantManifestStore, query: VariantManifestQuery) -> list[VariantManifest]:
    return query.apply(store.list())


class VariantManifestStep(Protocol):
    """One step of the variant manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantManifest, value: float) -> float: ...


@dataclass
class VariantManifestWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: VariantManifest, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentVariantManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapVariantManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredVariantManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedVariantManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingVariantManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: VariantManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class VariantManifestEngine:
    """Runs the variant manifest steps in order and keeps a trace of each."""

    steps: list[VariantManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: VariantManifest) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[VariantManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_variant_manifest_engine(flags: Registry) -> VariantManifestEngine:
    return VariantManifestEngine(
        steps=[VariantManifestWatermarkOffsetAdjuster(weight=1.43), PercentVariantManifestAdjuster(percent=-6.5), CapVariantManifestAdjuster(cap=13173.0), TieredVariantManifestAdjuster(bounds=[1577.0, 6768.0], rates=[0.88, 0.81]), FlaggedVariantManifestAdjuster(flags=flags, flag="variant-manifest-fallback", percent=1.9), RoundingVariantManifestAdjuster(step=0.05)],
        trace=[],
        floor=4.8,
        ceiling=48905.0,
    )


@dataclass
class VariantManifestView:
    """How screens and exports show a variant manifest."""

    code: str
    label: str
    currency: str
    category: str
    weight: str
    watermark: str
    dataset_id_text: str
    cost_text: str
    pinned_text: str
    status_label: str


def to_variant_manifest_view(item: VariantManifest) -> VariantManifestView:
    return VariantManifestView(
        code=truncate(item.code, 40),
        label=item.label,
        currency=item.currency,
        category=item.category,
        weight=format(item.weight, ".2f"),
        watermark=str(item.watermark),
        dataset_id_text=item.dataset_id,
        cost_text=format(item.cost, ".2f"),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_variant_manifest_views(items: list[VariantManifest]) -> list[VariantManifestView]:
    views: list[VariantManifestView] = []
    for item in items:
        views.append(to_variant_manifest_view(item))
    return views


def sum_variant_manifest_view(view: VariantManifestView) -> float:
    parsed_weight = float(view.weight)
    parsed_watermark = int(view.watermark)
    parsed_cost = float(view.cost_text)
    return parsed_weight + float(parsed_watermark) + parsed_cost


@dataclass
class VariantManifestReport:
    """Totals of variant manifests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_variant_manifest_report(title: str, items: list[VariantManifest], clock: Clock) -> VariantManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return VariantManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class VariantManifestDesk:
    """Moves variant manifests through their life cycle and keeps a journal of what it did."""

    store: VariantManifestStore
    validator: VariantManifestValidator
    clock: Clock
    journal: list[str]
    engine: VariantManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantManifestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantManifestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant manifest {code} not found")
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


def new_variant_manifest_desk(store: VariantManifestStore, clock: Clock, flags: Registry) -> VariantManifestDesk:
    return VariantManifestDesk(
        store=store,
        validator=default_variant_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_manifest_engine(flags),
    )


def variant_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_variant_manifest_code(code: str) -> str:
    """Puts a variant manifest code in its canonical VM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VM-"):
        return clean
    return f"VM-{clean.replace(' ', '-')}"


def merge_variant_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_variant_summaries_for_manifest(items: list[VariantSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_variant_manifests_from_summary(items: list[VariantSummary]) -> list[VariantManifest]:
    out: list[VariantManifest] = []
    for item in items:
        derived = new_variant_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_variant_manifest(item: VariantManifest) -> str:
    return variant_rule_bucket(item.effective_value())
