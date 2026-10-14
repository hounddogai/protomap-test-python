"""Parameter bundles: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.tier.batched_export_audit import classify_batched_export_audit
from acme_data.domains.notebooks.export_item.tier.batched_export_snapshot import BatchedExportSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterBundleStatus(StrEnum):
    """Where a parameter bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ParameterBundle:
    """One parameter bundle, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    schema_version: int
    approved: bool
    attributes: dict[str, str]
    contact_email: str
    status: ParameterBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ParameterBundleStatus) -> bool:
        match self.status:
            case ParameterBundleStatus.PROPOSED:
                match next_:
                    case ParameterBundleStatus.APPROVED | ParameterBundleStatus.REJECTED:
                        return True
                return False
            case ParameterBundleStatus.APPROVED:
                return next_ == ParameterBundleStatus.WITHDRAWN
            case ParameterBundleStatus.REJECTED:
                match next_:
                    case ParameterBundleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'parameter bundle'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> ParameterBundle:
        return ParameterBundle(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            schema_version=self.schema_version,
            approved=self.approved,
            attributes=self.attributes,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_parameter_bundle(code: str, name: str) -> ParameterBundle:
    """Starts a parameter bundle in status proposed."""
    return ParameterBundle(
        code=code,
        name=name,
        model_id="",
        schema_version=0,
        approved=False,
        attributes={},
        contact_email="",
        status=ParameterBundleStatus.PROPOSED,
    )


class ParameterBundleRule(Protocol):
    """A rule a parameter bundle must pass. Check returns its problems, or none."""

    def check(self, item: ParameterBundle) -> list[str]: ...


@dataclass
class ParameterBundleContactEmailLengthRule:
    max_length: int

    def check(self, item: ParameterBundle) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterBundleRequiredModelIdRule:
    message: str

    def check(self, item: ParameterBundle) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterBundleRequiredCodeRule:
    message: str

    def check(self, item: ParameterBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterBundleNameLengthRule:
    max_length: int

    def check(self, item: ParameterBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterBundleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ParameterBundle) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterBundleCodePrefixRule:
    prefix: str

    def check(self, item: ParameterBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterBundleValidator:
    """Runs every rule of a parameter bundle."""

    rules: list[ParameterBundleRule]

    def validate(self, item: ParameterBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ParameterBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_bundle_validator() -> ParameterBundleValidator:
    return ParameterBundleValidator(
        rules=[ParameterBundleContactEmailLengthRule(max_length=255), ParameterBundleRequiredModelIdRule(message="parameter bundle needs this field"), ParameterBundleRequiredCodeRule(message="parameter bundle needs this field"), ParameterBundleNameLengthRule(max_length=86400), ParameterBundleSchemaVersionRangeRule(min=86400, max=86400), ParameterBundleCodePrefixRule(prefix="X")],
    )


class ParameterBundleStore(Protocol):
    """Keeps parameter bundles by code."""

    def find(self, code: str) -> ParameterBundle | None: ...

    def save(self, item: ParameterBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterBundle]: ...


@dataclass
class MemoryParameterBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterBundle]
    order: list[str]

    def find(self, code: str) -> ParameterBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterBundle) -> None:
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

    def list(self) -> list[ParameterBundle]:
        out: list[ParameterBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_bundle_store() -> ParameterBundleStore:
    return MemoryParameterBundleStore(items={}, order=[])


@dataclass
class CachedParameterBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterBundleStore
    entries: dict[str, ParameterBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterBundle]:
        return self.inner.list()


def new_cached_parameter_bundle_store(
    inner: MemoryParameterBundleStore,
    ttl: int,
    clock: Clock,
) -> ParameterBundleStore:
    return CachedParameterBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterBundleQuery:
    """Selects parameter bundles. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterBundle]) -> list[ParameterBundle]:
        matched: list[ParameterBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_bundles(store: ParameterBundleStore, query: ParameterBundleQuery) -> list[ParameterBundle]:
    return query.apply(store.list())


class ParameterBundleModifier(Protocol):
    """One step of the parameter bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterBundle, value: float) -> float: ...


@dataclass
class FlaggedParameterBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ParameterBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ParameterBundleSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: ParameterBundle, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class RoundingParameterBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameParameterBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ParameterBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapParameterBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ParameterBundleEngine:
    """Runs the parameter bundle steps in order and keeps a trace of each."""

    steps: list[ParameterBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ParameterBundle) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_parameter_bundle_engine(flags: Registry) -> ParameterBundleEngine:
    return ParameterBundleEngine(
        steps=[FlaggedParameterBundleAdjuster(flags=flags, flag="parameter-bundle-manual", percent=-4.4), ParameterBundleSchemaVersionOffsetAdjuster(weight=1.21), RoundingParameterBundleAdjuster(step=0.5), NameParameterBundleAdjuster(factors={"south": 0.99}), CapParameterBundleAdjuster(cap=42073.0)],
        trace=[],
        floor=4.1,
        ceiling=42152.6,
    )


@dataclass
class ParameterBundleView:
    """How screens and exports show a parameter bundle."""

    code: str
    name_text: str
    model_id: str
    schema_version: str
    approved: str
    contact_email: str
    status_label: str


def to_parameter_bundle_view(item: ParameterBundle) -> ParameterBundleView:
    return ParameterBundleView(
        code=item.code,
        name_text=item.name,
        model_id=truncate(item.model_id, 64),
        schema_version=str(item.schema_version),
        approved=f"{item.approved}",
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_parameter_bundle_views(items: list[ParameterBundle]) -> list[ParameterBundleView]:
    views: list[ParameterBundleView] = []
    for item in items:
        views.append(to_parameter_bundle_view(item))
    return views


def sum_parameter_bundle_view(view: ParameterBundleView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class ParameterBundleReport:
    """Totals of parameter bundles by name."""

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


def build_parameter_bundle_report(title: str, items: list[ParameterBundle], clock: Clock) -> ParameterBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ParameterBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_parameter_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("parameter-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_parameter_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_parameter_bundle_code(code: str) -> str:
    """Puts a parameter bundle code in its canonical PB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PB-"):
        return clean
    return f"PB-{clean.replace(' ', '-')}"


def summarize_batched_export_snapshots_for_bundle(items: list[BatchedExportSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_parameter_bundles_from_snapshot(items: list[BatchedExportSnapshot]) -> list[ParameterBundle]:
    out: list[ParameterBundle] = []
    for item in items:
        derived = new_parameter_bundle(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_parameter_bundle(item: ParameterBundle) -> str:
    return classify_batched_export_audit(item.measured_value())
