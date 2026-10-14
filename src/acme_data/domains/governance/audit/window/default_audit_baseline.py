"""Default audit baselines: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.snapshot.batched_retention_snapshot import (
    classify_batched_retention_snapshot,
)
from acme_data.domains.governance.retention.snapshot.strict_retention_review import StrictRetentionReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class DefaultAuditBaselineStatus(StrEnum):
    """Where a default audit baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultAuditBaseline:
    """A default audit baseline. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    budget: float
    country: str
    external_ref: str
    notes: str
    status: DefaultAuditBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAuditBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultAuditBaselineStatus) -> bool:
        match self.status:
            case DefaultAuditBaselineStatus.REQUESTED:
                return next_ == DefaultAuditBaselineStatus.GRANTED or next_ == DefaultAuditBaselineStatus.REVOKED
            case DefaultAuditBaselineStatus.GRANTED:
                return next_ == DefaultAuditBaselineStatus.REVOKED or next_ == DefaultAuditBaselineStatus.EXPIRED
            case DefaultAuditBaselineStatus.REVOKED:
                return next_ == DefaultAuditBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultAuditBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default audit baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default audit baseline'} {self.code}"

    def net_total(self) -> float:
        return round(self.budget - float(self.window_days), 2)

    def copy(self) -> DefaultAuditBaseline:
        return DefaultAuditBaseline(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            budget=self.budget,
            country=self.country,
            external_ref=self.external_ref,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_audit_baseline(code: str, name: str) -> DefaultAuditBaseline:
    """Starts a default audit baseline in status requested."""
    return DefaultAuditBaseline(
        code=code,
        name=name,
        window_days=0,
        budget=0.0,
        country="",
        external_ref="",
        notes="",
        status=DefaultAuditBaselineStatus.REQUESTED,
    )


class DefaultAuditBaselineRule(Protocol):
    """A rule a default audit baseline must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAuditBaseline) -> list[str]: ...


@dataclass
class DefaultAuditBaselineRequiredCountryRule:
    message: str

    def check(self, item: DefaultAuditBaseline) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAuditBaselineCodeLengthRule:
    max_length: int

    def check(self, item: DefaultAuditBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAuditBaselineCodePrefixRule:
    prefix: str

    def check(self, item: DefaultAuditBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultAuditBaselineRequiredCodeRule:
    message: str

    def check(self, item: DefaultAuditBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAuditBaselineWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultAuditBaseline) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultAuditBaselineRequiredNameRule:
    message: str

    def check(self, item: DefaultAuditBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAuditBaselineValidator:
    """Runs every rule of a default audit baseline."""

    rules: list[DefaultAuditBaselineRule]

    def validate(self, item: DefaultAuditBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultAuditBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAuditBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_audit_baseline_validator() -> DefaultAuditBaselineValidator:
    return DefaultAuditBaselineValidator(
        rules=[DefaultAuditBaselineRequiredCountryRule(message="default audit baseline needs this field"), DefaultAuditBaselineCodeLengthRule(max_length=64), DefaultAuditBaselineCodePrefixRule(prefix="REF"), DefaultAuditBaselineRequiredCodeRule(message="default audit baseline needs a value"), DefaultAuditBaselineWindowDaysRangeRule(min=80, max=3600), DefaultAuditBaselineRequiredNameRule(message="default audit baseline needs an entry")],
    )


class DefaultAuditBaselineStore(Protocol):
    """Keeps default audit baselines by code."""

    def find(self, code: str) -> DefaultAuditBaseline | None: ...

    def save(self, item: DefaultAuditBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAuditBaseline]: ...


@dataclass
class MemoryDefaultAuditBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAuditBaseline]
    order: list[str]

    def find(self, code: str) -> DefaultAuditBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAuditBaseline) -> None:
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

    def list(self) -> list[DefaultAuditBaseline]:
        out: list[DefaultAuditBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_audit_baseline_store() -> DefaultAuditBaselineStore:
    return MemoryDefaultAuditBaselineStore(items={}, order=[])


@dataclass
class CachedDefaultAuditBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAuditBaselineStore
    entries: dict[str, DefaultAuditBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAuditBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAuditBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAuditBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAuditBaseline]:
        return self.inner.list()


def new_cached_default_audit_baseline_store(
    inner: MemoryDefaultAuditBaselineStore,
    ttl: int,
    clock: Clock,
) -> DefaultAuditBaselineStore:
    return CachedDefaultAuditBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAuditBaselineQuery:
    """Selects default audit baselines. Empty fields match all."""

    country: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAuditBaseline) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAuditBaseline]) -> list[DefaultAuditBaseline]:
        matched: list[DefaultAuditBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_audit_baselines(
    store: DefaultAuditBaselineStore,
    query: DefaultAuditBaselineQuery,
) -> list[DefaultAuditBaseline]:
    return query.apply(store.list())


class DefaultAuditBaselineAdjuster(Protocol):
    """One step of the default audit baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultAuditBaseline, value: float) -> float: ...


@dataclass
class FlaggedDefaultAuditBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultAuditBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultAuditBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultAuditBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultAuditBaselineWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: DefaultAuditBaseline, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class CountryDefaultAuditBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DefaultAuditBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultAuditBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultAuditBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultAuditBaselineEngine:
    """Runs the default audit baseline steps in order and keeps a trace of each."""

    steps: list[DefaultAuditBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultAuditBaseline) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[DefaultAuditBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_audit_baseline_engine(flags: Registry) -> DefaultAuditBaselineEngine:
    return DefaultAuditBaselineEngine(
        steps=[FlaggedDefaultAuditBaselineAdjuster(flags=flags, flag="default-audit-baseline-capped", percent=-5.5), MinimumDefaultAuditBaselineAdjuster(minimum=0.1), DefaultAuditBaselineWindowDaysOffsetAdjuster(weight=0.73), CountryDefaultAuditBaselineAdjuster(factors={"central": 0.94, "retail": 1.18}), TieredDefaultAuditBaselineAdjuster(bounds=[2972.0, 9064.0, 9096.0], rates=[1.06, 0.98, 1.08])],
        trace=[],
        floor=1.1,
        ceiling=9608.1,
    )


@dataclass
class DefaultAuditBaselineView:
    """How screens and exports show a default audit baseline."""

    code_text: str
    name_text: str
    window_days: str
    budget: str
    country: str
    external_ref_text: str
    notes: str
    status_label: str


def to_default_audit_baseline_view(item: DefaultAuditBaseline) -> DefaultAuditBaselineView:
    return DefaultAuditBaselineView(
        code_text=item.code,
        name_text=item.name,
        window_days=str(item.window_days),
        budget=format(item.budget, ".2f"),
        country=truncate(item.country, 64),
        external_ref_text=item.external_ref,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_default_audit_baseline_views(items: list[DefaultAuditBaseline]) -> list[DefaultAuditBaselineView]:
    views: list[DefaultAuditBaselineView] = []
    for item in items:
        views.append(to_default_audit_baseline_view(item))
    return views


def sum_default_audit_baseline_view(view: DefaultAuditBaselineView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_budget = float(view.budget)
    return float(parsed_window_days) + parsed_budget


@dataclass
class DefaultAuditBaselineManager:
    """Moves default audit baselines through their life cycle and keeps a journal of what it did."""

    store: DefaultAuditBaselineStore
    validator: DefaultAuditBaselineValidator
    clock: Clock
    journal: list[str]
    engine: DefaultAuditBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultAuditBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultAuditBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit baseline {code} not found")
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


def new_default_audit_baseline_manager(
    store: DefaultAuditBaselineStore,
    clock: Clock,
    flags: Registry,
) -> DefaultAuditBaselineManager:
    return DefaultAuditBaselineManager(
        store=store,
        validator=default_default_audit_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_default_audit_baseline_engine(flags),
    )


def merge_default_audit_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_default_audit_baseline_code(code: str) -> str:
    """Puts a default audit baseline code in its canonical DAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DAB-"):
        return clean
    return f"DAB-{clean.replace(' ', '-')}"


def summarize_strict_retention_reviews_for_baseline(items: list[StrictRetentionReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_default_audit_baselines_from_review(items: list[StrictRetentionReview]) -> list[DefaultAuditBaseline]:
    out: list[DefaultAuditBaseline] = []
    for item in items:
        derived = new_default_audit_baseline(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_default_audit_baseline(item: DefaultAuditBaseline) -> str:
    return classify_batched_retention_snapshot(item.net_total())
