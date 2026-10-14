"""Seasonal consent entries: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.cycle.pending_purpose_checkpoint import pending_purpose_checkpoint_bucket
from acme_data.domains.governance.purpose.cycle.purpose_cycle import PurposeCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalConsentEntryStatus(StrEnum):
    """Where a seasonal consent entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalConsentEntry:
    """A seasonal consent entry. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    weight: float
    sample_rate: float
    cost: float
    budget: float
    status: SeasonalConsentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsentEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsentEntryStatus) -> bool:
        match self.status:
            case SeasonalConsentEntryStatus.REQUESTED:
                return next_ == SeasonalConsentEntryStatus.GRANTED or next_ == SeasonalConsentEntryStatus.REVOKED
            case SeasonalConsentEntryStatus.GRANTED:
                match next_:
                    case SeasonalConsentEntryStatus.EXPIRED:
                        return True
                return False
            case SeasonalConsentEntryStatus.REVOKED:
                return next_ == SeasonalConsentEntryStatus.EXPIRED
        return False

    def move_to(self, next_: SeasonalConsentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consent entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_load(self) -> float:
        return round(self.weight * self.budget, 2)

    def copy(self) -> SeasonalConsentEntry:
        return SeasonalConsentEntry(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            weight=self.weight,
            sample_rate=self.sample_rate,
            cost=self.cost,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_consent_entry(code: str, name: str) -> SeasonalConsentEntry:
    """Starts a seasonal consent entry in status requested."""
    return SeasonalConsentEntry(
        code=code,
        name=name,
        dataset_id="",
        weight=0.0,
        sample_rate=0.0,
        cost=0.0,
        budget=0.0,
        status=SeasonalConsentEntryStatus.REQUESTED,
    )


class SeasonalConsentEntryRule(Protocol):
    """A rule a seasonal consent entry must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalConsentEntry) -> list[str]: ...


@dataclass
class SeasonalConsentEntryRequiredDatasetIdRule:
    message: str

    def check(self, item: SeasonalConsentEntry) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsentEntryCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalConsentEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalConsentEntryCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalConsentEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalConsentEntryRequiredNameRule:
    message: str

    def check(self, item: SeasonalConsentEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalConsentEntrySampleRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalConsentEntry) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class SeasonalConsentEntryValidator:
    """Runs every rule of a seasonal consent entry."""

    rules: list[SeasonalConsentEntryRule]

    def validate(self, item: SeasonalConsentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalConsentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalConsentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_consent_entry_validator() -> SeasonalConsentEntryValidator:
    return SeasonalConsentEntryValidator(
        rules=[SeasonalConsentEntryRequiredDatasetIdRule(message="seasonal consent entry needs this field"), SeasonalConsentEntryCodeLengthRule(max_length=64), SeasonalConsentEntryCodePrefixRule(prefix="X"), SeasonalConsentEntryRequiredNameRule(message="seasonal consent entry needs this field"), SeasonalConsentEntrySampleRateRangeRule(min=3.1, max=2210.7)],
    )


class SeasonalConsentEntryStore(Protocol):
    """Keeps seasonal consent entries by code."""

    def find(self, code: str) -> SeasonalConsentEntry | None: ...

    def save(self, item: SeasonalConsentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalConsentEntry]: ...


@dataclass
class MemorySeasonalConsentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalConsentEntry]
    order: list[str]

    def find(self, code: str) -> SeasonalConsentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalConsentEntry) -> None:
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

    def list(self) -> list[SeasonalConsentEntry]:
        out: list[SeasonalConsentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_consent_entry_store() -> SeasonalConsentEntryStore:
    return MemorySeasonalConsentEntryStore(items={}, order=[])


@dataclass
class CachedSeasonalConsentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalConsentEntryStore
    entries: dict[str, SeasonalConsentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalConsentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalConsentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalConsentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalConsentEntry]:
        return self.inner.list()


def new_cached_seasonal_consent_entry_store(
    inner: MemorySeasonalConsentEntryStore,
    ttl: int,
    clock: Clock,
) -> SeasonalConsentEntryStore:
    return CachedSeasonalConsentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalConsentEntryQuery:
    """Selects seasonal consent entries. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalConsentEntry) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalConsentEntry]) -> list[SeasonalConsentEntry]:
        matched: list[SeasonalConsentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_consent_entries(
    store: SeasonalConsentEntryStore,
    query: SeasonalConsentEntryQuery,
) -> list[SeasonalConsentEntry]:
    return query.apply(store.list())


class SeasonalConsentEntryModifier(Protocol):
    """One step of the seasonal consent entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConsentEntry, value: float) -> float: ...


@dataclass
class FlaggedSeasonalConsentEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalConsentEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalConsentEntryCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: SeasonalConsentEntry, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class TieredSeasonalConsentEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalConsentEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalConsentEntryEngine:
    """Runs the seasonal consent entry steps in order and keeps a trace of each."""

    steps: list[SeasonalConsentEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalConsentEntry) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalConsentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_consent_entry_engine(flags: Registry) -> SeasonalConsentEntryEngine:
    return SeasonalConsentEntryEngine(
        steps=[FlaggedSeasonalConsentEntryAdjuster(flags=flags, flag="seasonal-consent-entry-manual", percent=7.8), SeasonalConsentEntryCostOffsetAdjuster(weight=1.05), TieredSeasonalConsentEntryAdjuster(bounds=[5023.0, 5869.0], rates=[0.8, 0.83])],
        trace=[],
        floor=1.7,
        ceiling=43120.9,
    )


@dataclass
class SeasonalConsentEntryView:
    """How screens and exports show a seasonal consent entry."""

    code: str
    name: str
    dataset_id: str
    weight: str
    sample_rate: str
    cost_text: str
    budget: str
    status_label: str


def to_seasonal_consent_entry_view(item: SeasonalConsentEntry) -> SeasonalConsentEntryView:
    return SeasonalConsentEntryView(
        code=truncate(item.code, 40),
        name=item.name,
        dataset_id=item.dataset_id,
        weight=format(item.weight, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        cost_text=format(item.cost, ".2f"),
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_consent_entry_views(items: list[SeasonalConsentEntry]) -> list[SeasonalConsentEntryView]:
    views: list[SeasonalConsentEntryView] = []
    for item in items:
        views.append(to_seasonal_consent_entry_view(item))
    return views


def sum_seasonal_consent_entry_view(view: SeasonalConsentEntryView) -> float:
    parsed_weight = float(view.weight)
    parsed_sample_rate = float(view.sample_rate)
    parsed_cost = float(view.cost_text)
    return parsed_weight + parsed_sample_rate + parsed_cost


@dataclass
class SeasonalConsentEntryReport:
    """Totals of seasonal consent entries by name."""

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


def build_seasonal_consent_entry_report(
    title: str,
    items: list[SeasonalConsentEntry],
    clock: Clock,
) -> SeasonalConsentEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalConsentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalConsentEntryDesk:
    """Moves seasonal consent entries through their life cycle and keeps a journal of what it did."""

    store: SeasonalConsentEntryStore
    validator: SeasonalConsentEntryValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalConsentEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal consent entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalConsentEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal consent entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalConsentEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal consent entry {code} not found")
        result = self.engine.price(item)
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


def new_seasonal_consent_entry_desk(
    store: SeasonalConsentEntryStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalConsentEntryDesk:
    return SeasonalConsentEntryDesk(
        store=store,
        validator=default_seasonal_consent_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_consent_entry_engine(flags),
    )


def probe_seasonal_consent_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-consent-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_consent_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_seasonal_consent_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_consent_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_purpose_cycles_for_entry(items: list[PurposeCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_seasonal_consent_entries_from_cycle(items: list[PurposeCycle]) -> list[SeasonalConsentEntry]:
    out: list[SeasonalConsentEntry] = []
    for item in items:
        derived = new_seasonal_consent_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_seasonal_consent_entry(item: SeasonalConsentEntry) -> str:
    return pending_purpose_checkpoint_bucket(item.projected_load())
