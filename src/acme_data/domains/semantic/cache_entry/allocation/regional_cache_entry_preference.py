"""Regional cache entry preferences: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.manual_path_template.default_join_path_review import (
    default_join_path_review_weight,
)
from acme_data.domains.semantic.join_path.manual_path_template.legacy_join_path_template import (
    LegacyJoinPathTemplate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalCacheEntryPreferenceStatus(StrEnum):
    """Where a regional cache entry preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalCacheEntryPreference:
    """One regional cache entry preference, with what the planners need to act on it."""

    code: str
    title: str
    schema_version: int
    archived: bool
    job_id: str
    status: RegionalCacheEntryPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCacheEntryPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalCacheEntryPreferenceStatus) -> bool:
        match self.status:
            case RegionalCacheEntryPreferenceStatus.OPEN:
                match next_:
                    case RegionalCacheEntryPreferenceStatus.IN_REVIEW | RegionalCacheEntryPreferenceStatus.RESOLVED:
                        return True
                return False
            case RegionalCacheEntryPreferenceStatus.IN_REVIEW:
                return next_ == RegionalCacheEntryPreferenceStatus.RESOLVED or next_ == RegionalCacheEntryPreferenceStatus.ARCHIVED
            case RegionalCacheEntryPreferenceStatus.RESOLVED:
                return next_ == RegionalCacheEntryPreferenceStatus.REOPENED or next_ == RegionalCacheEntryPreferenceStatus.ARCHIVED
            case RegionalCacheEntryPreferenceStatus.REOPENED:
                return next_ == RegionalCacheEntryPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalCacheEntryPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cache entry preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> RegionalCacheEntryPreference:
        return RegionalCacheEntryPreference(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            archived=self.archived,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_cache_entry_preference(code: str, title: str) -> RegionalCacheEntryPreference:
    """Starts a regional cache entry preference in status open."""
    return RegionalCacheEntryPreference(
        code=code,
        title=title,
        schema_version=0,
        archived=False,
        job_id="",
        status=RegionalCacheEntryPreferenceStatus.OPEN,
    )


class RegionalCacheEntryPreferenceRule(Protocol):
    """A rule a regional cache entry preference must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCacheEntryPreference) -> list[str]: ...


@dataclass
class RegionalCacheEntryPreferenceAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RegionalCacheEntryPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is too long"]
        return []


@dataclass
class RegionalCacheEntryPreferenceRequiredJobIdRule:
    message: str

    def check(self, item: RegionalCacheEntryPreference) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCacheEntryPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: RegionalCacheEntryPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCacheEntryPreferenceValidator:
    """Runs every rule of a regional cache entry preference."""

    rules: list[RegionalCacheEntryPreferenceRule]

    def validate(self, item: RegionalCacheEntryPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalCacheEntryPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCacheEntryPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cache_entry_preference_validator() -> RegionalCacheEntryPreferenceValidator:
    return RegionalCacheEntryPreferenceValidator(
        rules=[RegionalCacheEntryPreferenceAllowedTitleRule(allowed=["rolling"]), RegionalCacheEntryPreferenceRequiredJobIdRule(message="regional cache entry preference needs a value"), RegionalCacheEntryPreferenceCodeLengthRule(max_length=16)],
    )


class RegionalCacheEntryPreferenceStore(Protocol):
    """Keeps regional cache entry preferences by code."""

    def find(self, code: str) -> RegionalCacheEntryPreference | None: ...

    def save(self, item: RegionalCacheEntryPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCacheEntryPreference]: ...


@dataclass
class MemoryRegionalCacheEntryPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCacheEntryPreference]
    order: list[str]

    def find(self, code: str) -> RegionalCacheEntryPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCacheEntryPreference) -> None:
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

    def list(self) -> list[RegionalCacheEntryPreference]:
        out: list[RegionalCacheEntryPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cache_entry_preference_store() -> RegionalCacheEntryPreferenceStore:
    return MemoryRegionalCacheEntryPreferenceStore(items={}, order=[])


@dataclass
class CachedRegionalCacheEntryPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCacheEntryPreferenceStore
    entries: dict[str, RegionalCacheEntryPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCacheEntryPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCacheEntryPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCacheEntryPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCacheEntryPreference]:
        return self.inner.list()


def new_cached_regional_cache_entry_preference_store(
    inner: MemoryRegionalCacheEntryPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RegionalCacheEntryPreferenceStore:
    return CachedRegionalCacheEntryPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCacheEntryPreferenceQuery:
    """Selects regional cache entry preferences. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCacheEntryPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCacheEntryPreference]) -> list[RegionalCacheEntryPreference]:
        matched: list[RegionalCacheEntryPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cache_entry_preferences(
    store: RegionalCacheEntryPreferenceStore,
    query: RegionalCacheEntryPreferenceQuery,
) -> list[RegionalCacheEntryPreference]:
    return query.apply(store.list())


class RegionalCacheEntryPreferenceAdjuster(Protocol):
    """One step of the regional cache entry preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCacheEntryPreference, value: float) -> float: ...


@dataclass
class FlaggedRegionalCacheEntryPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCacheEntryPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleRegionalCacheEntryPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalCacheEntryPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRegionalCacheEntryPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCacheEntryPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalCacheEntryPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalCacheEntryPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalCacheEntryPreferenceEngine:
    """Runs the regional cache entry preference steps in order and keeps a trace of each."""

    steps: list[RegionalCacheEntryPreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalCacheEntryPreference) -> float:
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

    def evaluate_all(self, items: list[RegionalCacheEntryPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_cache_entry_preference_engine(flags: Registry) -> RegionalCacheEntryPreferenceEngine:
    return RegionalCacheEntryPreferenceEngine(
        steps=[FlaggedRegionalCacheEntryPreferenceAdjuster(flags=flags, flag="regional-cache-entry-preference-fallback", percent=-1.2), TitleRegionalCacheEntryPreferenceAdjuster(factors={"central": 1.13, "online": 1.21, "south": 0.97}), TieredRegionalCacheEntryPreferenceAdjuster(bounds=[373.0, 6920.0, 9832.0], rates=[1.13, 1.03, 1.05]), RoundingRegionalCacheEntryPreferenceAdjuster(step=0.5)],
        trace=[],
        floor=2.0,
        ceiling=45279.6,
    )


@dataclass
class RegionalCacheEntryPreferenceView:
    """How screens and exports show a regional cache entry preference."""

    code_text: str
    title: str
    schema_version: str
    archived_text: str
    job_id: str
    status_label: str


def to_regional_cache_entry_preference_view(item: RegionalCacheEntryPreference) -> RegionalCacheEntryPreferenceView:
    return RegionalCacheEntryPreferenceView(
        code_text=item.code,
        title=truncate(item.title, 80),
        schema_version=str(item.schema_version),
        archived_text=f"{item.archived}",
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_cache_entry_preference_views(
    items: list[RegionalCacheEntryPreference],
) -> list[RegionalCacheEntryPreferenceView]:
    views: list[RegionalCacheEntryPreferenceView] = []
    for item in items:
        views.append(to_regional_cache_entry_preference_view(item))
    return views


def sum_regional_cache_entry_preference_view(view: RegionalCacheEntryPreferenceView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class RegionalCacheEntryPreferenceCoordinator:
    """Moves regional cache entry preferences through their life cycle and keeps a journal of what it did."""

    store: RegionalCacheEntryPreferenceStore
    validator: RegionalCacheEntryPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCacheEntryPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCacheEntryPreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCacheEntryPreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cache entry preference {code} not found")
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


def new_regional_cache_entry_preference_coordinator(
    store: RegionalCacheEntryPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> RegionalCacheEntryPreferenceCoordinator:
    return RegionalCacheEntryPreferenceCoordinator(
        store=store,
        validator=default_regional_cache_entry_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_cache_entry_preference_engine(flags),
    )


def regional_cache_entry_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_regional_cache_entry_preference_code(code: str) -> str:
    """Puts a regional cache entry preference code in its canonical RCEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCEP-"):
        return clean
    return f"RCEP-{clean.replace(' ', '-')}"


def regional_cache_entry_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5959.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5959.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_legacy_join_path_templates_for_preference(items: list[LegacyJoinPathTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_regional_cache_entry_preferences_from_template(
    items: list[LegacyJoinPathTemplate],
) -> list[RegionalCacheEntryPreference]:
    out: list[RegionalCacheEntryPreference] = []
    for item in items:
        derived = new_regional_cache_entry_preference(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_regional_cache_entry_preference(item: RegionalCacheEntryPreference) -> float:
    return default_join_path_review_weight(5, True)
