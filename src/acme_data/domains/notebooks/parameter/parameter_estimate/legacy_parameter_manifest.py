"""Legacy parameter manifests: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.run_quota.default_cell_run_summary import (
    DefaultCellRunSummary,
    classify_default_cell_run_summary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyParameterManifestStatus(StrEnum):
    """Where a legacy parameter manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyParameterManifest:
    """A legacy parameter manifest as the parameter team keeps it."""

    code: str
    name: str
    quantity: int
    margin: float
    discount: float
    floor_value: float
    sample_rate: float
    notes: str
    attributes: dict[str, str]
    label: str
    status: LegacyParameterManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyParameterManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyParameterManifestStatus) -> bool:
        match self.status:
            case LegacyParameterManifestStatus.PROPOSED:
                return next_ == LegacyParameterManifestStatus.REJECTED or next_ == LegacyParameterManifestStatus.WITHDRAWN
            case LegacyParameterManifestStatus.APPROVED:
                match next_:
                    case LegacyParameterManifestStatus.REJECTED:
                        return True
                return False
            case LegacyParameterManifestStatus.REJECTED:
                return next_ == LegacyParameterManifestStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyParameterManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy parameter manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy parameter manifest'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(self.floor_value - float(self.quantity), 2)

    def copy(self) -> LegacyParameterManifest:
        return LegacyParameterManifest(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            margin=self.margin,
            discount=self.discount,
            floor_value=self.floor_value,
            sample_rate=self.sample_rate,
            notes=self.notes,
            attributes=self.attributes,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_parameter_manifest(code: str, name: str) -> LegacyParameterManifest:
    """Starts a legacy parameter manifest in status proposed."""
    return LegacyParameterManifest(
        code=code,
        name=name,
        quantity=0,
        margin=0.0,
        discount=0.0,
        floor_value=0.0,
        sample_rate=0.0,
        notes="",
        attributes={},
        label="",
        status=LegacyParameterManifestStatus.PROPOSED,
    )


class LegacyParameterManifestRule(Protocol):
    """A rule a legacy parameter manifest must pass. Check returns its problems, or none."""

    def check(self, item: LegacyParameterManifest) -> list[str]: ...


@dataclass
class LegacyParameterManifestLabelLengthRule:
    max_length: int

    def check(self, item: LegacyParameterManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyParameterManifestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: LegacyParameterManifest) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class LegacyParameterManifestNotesLengthRule:
    max_length: int

    def check(self, item: LegacyParameterManifest) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyParameterManifestValidator:
    """Runs every rule of a legacy parameter manifest."""

    rules: list[LegacyParameterManifestRule]

    def validate(self, item: LegacyParameterManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyParameterManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyParameterManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_parameter_manifest_validator() -> LegacyParameterManifestValidator:
    return LegacyParameterManifestValidator(
        rules=[LegacyParameterManifestLabelLengthRule(max_length=255), LegacyParameterManifestDiscountRangeRule(min=3.7, max=4822.7), LegacyParameterManifestNotesLengthRule(max_length=1000)],
    )


class LegacyParameterManifestStore(Protocol):
    """Keeps legacy parameter manifests by code."""

    def find(self, code: str) -> LegacyParameterManifest | None: ...

    def save(self, item: LegacyParameterManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyParameterManifest]: ...


@dataclass
class MemoryLegacyParameterManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyParameterManifest]
    order: list[str]

    def find(self, code: str) -> LegacyParameterManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyParameterManifest) -> None:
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

    def list(self) -> list[LegacyParameterManifest]:
        out: list[LegacyParameterManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_parameter_manifest_store() -> LegacyParameterManifestStore:
    return MemoryLegacyParameterManifestStore(items={}, order=[])


@dataclass
class CachedLegacyParameterManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyParameterManifestStore
    entries: dict[str, LegacyParameterManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyParameterManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyParameterManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyParameterManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyParameterManifest]:
        return self.inner.list()


def new_cached_legacy_parameter_manifest_store(
    inner: MemoryLegacyParameterManifestStore,
    ttl: int,
    clock: Clock,
) -> LegacyParameterManifestStore:
    return CachedLegacyParameterManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyParameterManifestQuery:
    """Selects legacy parameter manifests. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyParameterManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyParameterManifest]) -> list[LegacyParameterManifest]:
        matched: list[LegacyParameterManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_parameter_manifests(
    store: LegacyParameterManifestStore,
    query: LegacyParameterManifestQuery,
) -> list[LegacyParameterManifest]:
    return query.apply(store.list())


class LegacyParameterManifestModifier(Protocol):
    """One step of the legacy parameter manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyParameterManifest, value: float) -> float: ...


@dataclass
class FlaggedLegacyParameterManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyParameterManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameLegacyParameterManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyParameterManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyParameterManifestDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: LegacyParameterManifest, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class TieredLegacyParameterManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyParameterManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyParameterManifestEngine:
    """Runs the legacy parameter manifest steps in order and keeps a trace of each."""

    steps: list[LegacyParameterManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyParameterManifest) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[LegacyParameterManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_parameter_manifest_engine(flags: Registry) -> LegacyParameterManifestEngine:
    return LegacyParameterManifestEngine(
        steps=[FlaggedLegacyParameterManifestAdjuster(flags=flags, flag="legacy-parameter-manifest-tiered", percent=-0.8), NameLegacyParameterManifestAdjuster(factors={"online": 0.87}), LegacyParameterManifestDiscountOffsetAdjuster(weight=0.38), TieredLegacyParameterManifestAdjuster(bounds=[4662.0, 5143.0], rates=[0.96, 0.84])],
        trace=[],
        floor=3.5,
        ceiling=99664.3,
    )


@dataclass
class LegacyParameterManifestView:
    """How screens and exports show a legacy parameter manifest."""

    code_text: str
    name: str
    quantity: str
    margin: str
    discount: str
    floor_value: str
    sample_rate: str
    notes: str
    label: str
    status_label: str


def to_legacy_parameter_manifest_view(item: LegacyParameterManifest) -> LegacyParameterManifestView:
    return LegacyParameterManifestView(
        code_text=item.code,
        name=truncate(item.name, 120),
        quantity=str(item.quantity),
        margin=format(item.margin, ".2f"),
        discount=format(item.discount, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        notes=truncate(item.notes, 64),
        label=item.label,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_parameter_manifest_views(items: list[LegacyParameterManifest]) -> list[LegacyParameterManifestView]:
    views: list[LegacyParameterManifestView] = []
    for item in items:
        views.append(to_legacy_parameter_manifest_view(item))
    return views


def sum_legacy_parameter_manifest_view(view: LegacyParameterManifestView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_margin = float(view.margin)
    parsed_discount = float(view.discount)
    return float(parsed_quantity) + parsed_margin + parsed_discount


@dataclass
class LegacyParameterManifestReport:
    """Totals of legacy parameter manifests by name."""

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


def build_legacy_parameter_manifest_report(
    title: str,
    items: list[LegacyParameterManifest],
    clock: Clock,
) -> LegacyParameterManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyParameterManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyParameterManifestCoordinator:
    """Moves legacy parameter manifests through their life cycle and keeps a journal of what it did."""

    store: LegacyParameterManifestStore
    validator: LegacyParameterManifestValidator
    clock: Clock
    journal: list[str]
    engine: LegacyParameterManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy parameter manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyParameterManifestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy parameter manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyParameterManifestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy parameter manifest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_legacy_parameter_manifest_coordinator(
    store: LegacyParameterManifestStore,
    clock: Clock,
    flags: Registry,
) -> LegacyParameterManifestCoordinator:
    return LegacyParameterManifestCoordinator(
        store=store,
        validator=default_legacy_parameter_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_parameter_manifest_engine(flags),
    )


def probe_legacy_parameter_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-parameter-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_parameter_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_default_cell_run_summaries_for_manifest(items: list[DefaultCellRunSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_legacy_parameter_manifests_from_summary(
    items: list[DefaultCellRunSummary],
) -> list[LegacyParameterManifest]:
    out: list[LegacyParameterManifest] = []
    for item in items:
        derived = new_legacy_parameter_manifest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def rank_legacy_parameter_manifest(item: LegacyParameterManifest) -> str:
    return classify_default_cell_run_summary(item.adjusted_exposure())
