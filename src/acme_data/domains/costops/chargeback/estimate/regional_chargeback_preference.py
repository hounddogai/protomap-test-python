"""Regional chargeback preferences: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalChargebackPreferenceStatus(StrEnum):
    """Where a regional chargeback preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalChargebackPreference:
    """A regional chargeback preference as the chargeback team keeps it."""

    code: str
    label: str
    country: str
    discount: float
    currency: str
    external_ref: str
    margin: float
    feature_name: str
    limit: int
    visible: bool
    status: RegionalChargebackPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalChargebackPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalChargebackPreferenceStatus) -> bool:
        match self.status:
            case RegionalChargebackPreferenceStatus.NEW:
                match next_:
                    case RegionalChargebackPreferenceStatus.QUEUED:
                        return True
                return False
            case RegionalChargebackPreferenceStatus.QUEUED:
                match next_:
                    case RegionalChargebackPreferenceStatus.DONE | RegionalChargebackPreferenceStatus.FAILED:
                        return True
                return False
            case RegionalChargebackPreferenceStatus.RUNNING:
                return next_ == RegionalChargebackPreferenceStatus.DONE
            case RegionalChargebackPreferenceStatus.DONE:
                return next_ == RegionalChargebackPreferenceStatus.FAILED
        return False

    def move_to(self, next_: RegionalChargebackPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional chargeback preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(float(self.limit) + self.margin, 2)

    def copy(self) -> RegionalChargebackPreference:
        return RegionalChargebackPreference(
            code=self.code,
            label=self.label,
            country=self.country,
            discount=self.discount,
            currency=self.currency,
            external_ref=self.external_ref,
            margin=self.margin,
            feature_name=self.feature_name,
            limit=self.limit,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_chargeback_preference(code: str, label: str) -> RegionalChargebackPreference:
    """Starts a regional chargeback preference in status new."""
    return RegionalChargebackPreference(
        code=code,
        label=label,
        country="",
        discount=0.0,
        currency="",
        external_ref="",
        margin=0.0,
        feature_name="",
        limit=0,
        visible=False,
        status=RegionalChargebackPreferenceStatus.NEW,
    )


class RegionalChargebackPreferenceRule(Protocol):
    """A rule a regional chargeback preference must pass. Check returns its problems, or none."""

    def check(self, item: RegionalChargebackPreference) -> list[str]: ...


@dataclass
class RegionalChargebackPreferenceVisibleGuardRule:
    limit: float

    def check(self, item: RegionalChargebackPreference) -> list[str]:
        if item.visible and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while visible"]
        return []


@dataclass
class RegionalChargebackPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalChargebackPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class RegionalChargebackPreferenceMarginRangeRule:
    min: float
    max: float

    def check(self, item: RegionalChargebackPreference) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalChargebackPreferenceRequiredCurrencyRule:
    message: str

    def check(self, item: RegionalChargebackPreference) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackPreferenceRequiredCodeRule:
    message: str

    def check(self, item: RegionalChargebackPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackPreferenceValidator:
    """Runs every rule of a regional chargeback preference."""

    rules: list[RegionalChargebackPreferenceRule]

    def validate(self, item: RegionalChargebackPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalChargebackPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalChargebackPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_chargeback_preference_validator() -> RegionalChargebackPreferenceValidator:
    return RegionalChargebackPreferenceValidator(
        rules=[RegionalChargebackPreferenceVisibleGuardRule(limit=1.2), RegionalChargebackPreferenceAllowedCodeRule(allowed=["fallback", "weighted"]), RegionalChargebackPreferenceMarginRangeRule(min=7.2, max=4438.1), RegionalChargebackPreferenceRequiredCurrencyRule(message="regional chargeback preference needs an entry"), RegionalChargebackPreferenceRequiredCodeRule(message="regional chargeback preference needs an entry")],
    )


class RegionalChargebackPreferenceStore(Protocol):
    """Keeps regional chargeback preferences by code."""

    def find(self, code: str) -> RegionalChargebackPreference | None: ...

    def save(self, item: RegionalChargebackPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalChargebackPreference]: ...


@dataclass
class MemoryRegionalChargebackPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalChargebackPreference]
    order: list[str]

    def find(self, code: str) -> RegionalChargebackPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalChargebackPreference) -> None:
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

    def list(self) -> list[RegionalChargebackPreference]:
        out: list[RegionalChargebackPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_chargeback_preference_store() -> RegionalChargebackPreferenceStore:
    return MemoryRegionalChargebackPreferenceStore(items={}, order=[])


@dataclass
class CachedRegionalChargebackPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalChargebackPreferenceStore
    entries: dict[str, RegionalChargebackPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalChargebackPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalChargebackPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalChargebackPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalChargebackPreference]:
        return self.inner.list()


def new_cached_regional_chargeback_preference_store(
    inner: MemoryRegionalChargebackPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RegionalChargebackPreferenceStore:
    return CachedRegionalChargebackPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalChargebackPreferenceQuery:
    """Selects regional chargeback preferences. Empty fields match all."""

    country: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalChargebackPreference) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalChargebackPreference]) -> list[RegionalChargebackPreference]:
        matched: list[RegionalChargebackPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_chargeback_preferences(
    store: RegionalChargebackPreferenceStore,
    query: RegionalChargebackPreferenceQuery,
) -> list[RegionalChargebackPreference]:
    return query.apply(store.list())


class RegionalChargebackPreferenceStep(Protocol):
    """One step of the regional chargeback preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalChargebackPreference, value: float) -> float: ...


@dataclass
class CapRegionalChargebackPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalChargebackPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalChargebackPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalChargebackPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalChargebackPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalChargebackPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalChargebackPreferenceEngine:
    """Runs the regional chargeback preference steps in order and keeps a trace of each."""

    steps: list[RegionalChargebackPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalChargebackPreference) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[RegionalChargebackPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_chargeback_preference_engine() -> RegionalChargebackPreferenceEngine:
    return RegionalChargebackPreferenceEngine(
        steps=[CapRegionalChargebackPreferenceAdjuster(cap=43748.0), TieredRegionalChargebackPreferenceAdjuster(bounds=[3011.0, 5227.0, 9241.0], rates=[0.96, 1.19, 0.87]), RoundingRegionalChargebackPreferenceAdjuster(step=0.5)],
        trace=[],
        floor=1.6,
        ceiling=29494.9,
    )


@dataclass
class RegionalChargebackPreferenceView:
    """How screens and exports show a regional chargeback preference."""

    code: str
    label: str
    country: str
    discount: str
    currency_text: str
    external_ref: str
    margin: str
    feature_name: str
    limit: str
    visible: str
    status_label: str


def to_regional_chargeback_preference_view(item: RegionalChargebackPreference) -> RegionalChargebackPreferenceView:
    return RegionalChargebackPreferenceView(
        code=item.code,
        label=item.label,
        country=truncate(item.country, 80),
        discount=format(item.discount, ".2f"),
        currency_text=truncate(item.currency, 40),
        external_ref=item.external_ref,
        margin=format(item.margin, ".2f"),
        feature_name=truncate(item.feature_name, 40),
        limit=str(item.limit),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_chargeback_preference_views(
    items: list[RegionalChargebackPreference],
) -> list[RegionalChargebackPreferenceView]:
    views: list[RegionalChargebackPreferenceView] = []
    for item in items:
        views.append(to_regional_chargeback_preference_view(item))
    return views


def sum_regional_chargeback_preference_view(view: RegionalChargebackPreferenceView) -> float:
    parsed_discount = float(view.discount)
    parsed_margin = float(view.margin)
    parsed_limit = int(view.limit)
    return parsed_discount + parsed_margin + float(parsed_limit)


@dataclass
class RegionalChargebackPreferenceReport:
    """Totals of regional chargeback preferences by country."""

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


def build_regional_chargeback_preference_report(
    title: str,
    items: list[RegionalChargebackPreference],
    clock: Clock,
) -> RegionalChargebackPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalChargebackPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalChargebackPreferenceManager:
    """Moves regional chargeback preferences through their life cycle and keeps a journal of what it did."""

    store: RegionalChargebackPreferenceStore
    validator: RegionalChargebackPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: RegionalChargebackPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalChargebackPreferenceStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalChargebackPreferenceStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback preference {code} not found")
        result = self.engine.compute(item)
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


def new_regional_chargeback_preference_manager(
    store: RegionalChargebackPreferenceStore,
    clock: Clock,
) -> RegionalChargebackPreferenceManager:
    return RegionalChargebackPreferenceManager(
        store=store,
        validator=default_regional_chargeback_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_chargeback_preference_engine(),
    )


def merge_regional_chargeback_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_chargeback_preference(score: float) -> str:
    """Names the band a regional chargeback preference score falls in."""
    if score < 46.4:
        return "elevated"
    if score < 47.0:
        return "ok"
    return "high"


def normalize_regional_chargeback_preference_code(code: str) -> str:
    """Puts a regional chargeback preference code in its canonical RCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCP-"):
        return clean
    return f"RCP-{clean.replace(' ', '-')}"
