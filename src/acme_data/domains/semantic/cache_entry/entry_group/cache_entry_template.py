"""Cache entry templates: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.policy.pending_cache_entry_rollup import (
    PendingCacheEntryRollup,
    normalize_pending_cache_entry_rollup_code,
)
from acme_data.domains.semantic.view.batch.adaptive_view_manifest import classify_adaptive_view_manifest
from acme_data.domains.semantic.view.batch.view_score import ViewScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CacheEntryTemplateStatus(StrEnum):
    """Where a cache entry template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CacheEntryTemplate:
    """The record of a cache entry template and its current status."""

    code: str
    name: str
    country: str
    visible: bool
    attempts: int
    attributes: dict[str, str]
    reviewer: str
    owner_team: str
    minimum: float
    ceiling: float
    status: CacheEntryTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryTemplateStatus) -> bool:
        match self.status:
            case CacheEntryTemplateStatus.CREATED:
                return next_ == CacheEntryTemplateStatus.PUBLISHED
            case CacheEntryTemplateStatus.VALIDATED:
                match next_:
                    case CacheEntryTemplateStatus.PUBLISHED | CacheEntryTemplateStatus.RETIRED:
                        return True
                return False
            case CacheEntryTemplateStatus.PUBLISHED:
                match next_:
                    case CacheEntryTemplateStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cache entry template'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(float(self.attempts) - self.minimum, 2)

    def copy(self) -> CacheEntryTemplate:
        return CacheEntryTemplate(
            code=self.code,
            name=self.name,
            country=self.country,
            visible=self.visible,
            attempts=self.attempts,
            attributes=self.attributes,
            reviewer=self.reviewer,
            owner_team=self.owner_team,
            minimum=self.minimum,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cache_entry_template(code: str, name: str) -> CacheEntryTemplate:
    """Starts a cache entry template in status created."""
    return CacheEntryTemplate(
        code=code,
        name=name,
        country="",
        visible=False,
        attempts=0,
        attributes={},
        reviewer="",
        owner_team="",
        minimum=0.0,
        ceiling=0.0,
        status=CacheEntryTemplateStatus.CREATED,
    )


class CacheEntryTemplateRule(Protocol):
    """A rule a cache entry template must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryTemplate) -> list[str]: ...


@dataclass
class CacheEntryTemplateNameLengthRule:
    max_length: int

    def check(self, item: CacheEntryTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryTemplateMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryTemplate) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryTemplateRequiredCountryRule:
    message: str

    def check(self, item: CacheEntryTemplate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryTemplateValidator:
    """Runs every rule of a cache entry template."""

    rules: list[CacheEntryTemplateRule]

    def validate(self, item: CacheEntryTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CacheEntryTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_template_validator() -> CacheEntryTemplateValidator:
    return CacheEntryTemplateValidator(
        rules=[CacheEntryTemplateNameLengthRule(max_length=3600), CacheEntryTemplateMinimumRangeRule(min=8.9, max=337.5), CacheEntryTemplateRequiredCountryRule(message="cache entry template needs an entry")],
    )


class CacheEntryTemplateStore(Protocol):
    """Keeps cache entry templates by code."""

    def find(self, code: str) -> CacheEntryTemplate | None: ...

    def save(self, item: CacheEntryTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryTemplate]: ...


@dataclass
class MemoryCacheEntryTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryTemplate]
    order: list[str]

    def find(self, code: str) -> CacheEntryTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryTemplate) -> None:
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

    def list(self) -> list[CacheEntryTemplate]:
        out: list[CacheEntryTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_template_store() -> CacheEntryTemplateStore:
    return MemoryCacheEntryTemplateStore(items={}, order=[])


@dataclass
class CachedCacheEntryTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryTemplateStore
    entries: dict[str, CacheEntryTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryTemplate]:
        return self.inner.list()


def new_cached_cache_entry_template_store(
    inner: MemoryCacheEntryTemplateStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryTemplateStore:
    return CachedCacheEntryTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryTemplateQuery:
    """Selects cache entry templates. Empty fields match all."""

    country: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryTemplate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryTemplate]) -> list[CacheEntryTemplate]:
        matched: list[CacheEntryTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_templates(
    store: CacheEntryTemplateStore,
    query: CacheEntryTemplateQuery,
) -> list[CacheEntryTemplate]:
    return query.apply(store.list())


class CacheEntryTemplateModifier(Protocol):
    """One step of the cache entry template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryTemplate, value: float) -> float: ...


@dataclass
class RoundingCacheEntryTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryCacheEntryTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CacheEntryTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCacheEntryTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCacheEntryTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCacheEntryTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCacheEntryTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CacheEntryTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryTemplateEngine:
    """Runs the cache entry template steps in order and keeps a trace of each."""

    steps: list[CacheEntryTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryTemplate) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[CacheEntryTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_template_engine(flags: Registry) -> CacheEntryTemplateEngine:
    return CacheEntryTemplateEngine(
        steps=[RoundingCacheEntryTemplateAdjuster(step=0.1), CountryCacheEntryTemplateAdjuster(factors={"online": 0.74, "east": 0.72, "retail": 1.06}), MinimumCacheEntryTemplateAdjuster(minimum=39.7), CapCacheEntryTemplateAdjuster(cap=20391.0), PercentCacheEntryTemplateAdjuster(percent=23.2), FlaggedCacheEntryTemplateAdjuster(flags=flags, flag="cache-entry-template-lenient", percent=-9.0)],
        trace=[],
        floor=1.9,
        ceiling=43301.2,
    )


@dataclass
class CacheEntryTemplateManager:
    """Moves cache entry templates through their life cycle and keeps a journal of what it did."""

    store: CacheEntryTemplateStore
    validator: CacheEntryTemplateValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry template {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryTemplateStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryTemplateStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry template {code} not found")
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


def new_cache_entry_template_manager(
    store: CacheEntryTemplateStore,
    clock: Clock,
    flags: Registry,
) -> CacheEntryTemplateManager:
    return CacheEntryTemplateManager(
        store=store,
        validator=default_cache_entry_template_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_template_engine(flags),
    )


def merge_cache_entry_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cache_entry_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def cache_entry_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89376.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89376.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_cache_entry_rollups_for_template(items: list[PendingCacheEntryRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_cache_entry_templates_from_rollup(items: list[PendingCacheEntryRollup]) -> list[CacheEntryTemplate]:
    out: list[CacheEntryTemplate] = []
    for item in items:
        derived = new_cache_entry_template(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_cache_entry_template(item: CacheEntryTemplate) -> str:
    return normalize_pending_cache_entry_rollup_code(item.code)


def summarize_view_scores_for_template(items: list[ViewScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_cache_entry_templates_from_score(items: list[ViewScore]) -> list[CacheEntryTemplate]:
    out: list[CacheEntryTemplate] = []
    for item in items:
        derived = new_cache_entry_template(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_cache_entry_template(item: CacheEntryTemplate) -> str:
    return classify_adaptive_view_manifest(item.net_exposure())
