"""Regional query plan estimates: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.manual_path_template.default_join_path_review import (
    default_join_path_review_bucket,
)
from acme_data.domains.semantic.join_path.manual_path_template.primary_join_path_template import (
    PrimaryJoinPathTemplate,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class RegionalQueryPlanEstimateStatus(StrEnum):
    """Where a regional query plan estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalQueryPlanEstimate:
    """One regional query plan estimate, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    currency: str
    description: str
    bytes_scanned: int
    ceiling: float
    status: RegionalQueryPlanEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalQueryPlanEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalQueryPlanEstimateStatus) -> bool:
        match self.status:
            case RegionalQueryPlanEstimateStatus.IDLE:
                return next_ == RegionalQueryPlanEstimateStatus.WARMING or next_ == RegionalQueryPlanEstimateStatus.DRAINING
            case RegionalQueryPlanEstimateStatus.WARMING:
                return next_ == RegionalQueryPlanEstimateStatus.STOPPED
            case RegionalQueryPlanEstimateStatus.READY:
                return next_ == RegionalQueryPlanEstimateStatus.DRAINING or next_ == RegionalQueryPlanEstimateStatus.STOPPED
            case RegionalQueryPlanEstimateStatus.DRAINING:
                return next_ == RegionalQueryPlanEstimateStatus.STOPPED
        return False

    def move_to(self, next_: RegionalQueryPlanEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional query plan estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(self.drift * float(self.bytes_scanned), 2)

    def copy(self) -> RegionalQueryPlanEstimate:
        return RegionalQueryPlanEstimate(
            code=self.code,
            name=self.name,
            drift=self.drift,
            currency=self.currency,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_query_plan_estimate(code: str, name: str) -> RegionalQueryPlanEstimate:
    """Starts a regional query plan estimate in status idle."""
    return RegionalQueryPlanEstimate(
        code=code,
        name=name,
        drift=0.0,
        currency="",
        description="",
        bytes_scanned=0,
        ceiling=0.0,
        status=RegionalQueryPlanEstimateStatus.IDLE,
    )


class RegionalQueryPlanEstimateRule(Protocol):
    """A rule a regional query plan estimate must pass. Check returns its problems, or none."""

    def check(self, item: RegionalQueryPlanEstimate) -> list[str]: ...


@dataclass
class RegionalQueryPlanEstimateRequiredNameRule:
    message: str

    def check(self, item: RegionalQueryPlanEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQueryPlanEstimateDriftRangeRule:
    min: float
    max: float

    def check(self, item: RegionalQueryPlanEstimate) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalQueryPlanEstimateCodeLengthRule:
    max_length: int

    def check(self, item: RegionalQueryPlanEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalQueryPlanEstimateRequiredCurrencyRule:
    message: str

    def check(self, item: RegionalQueryPlanEstimate) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQueryPlanEstimateRequiredCodeRule:
    message: str

    def check(self, item: RegionalQueryPlanEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalQueryPlanEstimateCeilingRangeRule:
    min: float
    max: float

    def check(self, item: RegionalQueryPlanEstimate) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class RegionalQueryPlanEstimateValidator:
    """Runs every rule of a regional query plan estimate."""

    rules: list[RegionalQueryPlanEstimateRule]

    def validate(self, item: RegionalQueryPlanEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalQueryPlanEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalQueryPlanEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_query_plan_estimate_validator() -> RegionalQueryPlanEstimateValidator:
    return RegionalQueryPlanEstimateValidator(
        rules=[RegionalQueryPlanEstimateRequiredNameRule(message="regional query plan estimate needs this field"), RegionalQueryPlanEstimateDriftRangeRule(min=2.5, max=1976.1), RegionalQueryPlanEstimateCodeLengthRule(max_length=16), RegionalQueryPlanEstimateRequiredCurrencyRule(message="regional query plan estimate needs a value"), RegionalQueryPlanEstimateRequiredCodeRule(message="regional query plan estimate needs an entry"), RegionalQueryPlanEstimateCeilingRangeRule(min=6.2, max=3666.9)],
    )


class RegionalQueryPlanEstimateStore(Protocol):
    """Keeps regional query plan estimates by code."""

    def find(self, code: str) -> RegionalQueryPlanEstimate | None: ...

    def save(self, item: RegionalQueryPlanEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalQueryPlanEstimate]: ...


@dataclass
class MemoryRegionalQueryPlanEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalQueryPlanEstimate]
    order: list[str]

    def find(self, code: str) -> RegionalQueryPlanEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalQueryPlanEstimate) -> None:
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

    def list(self) -> list[RegionalQueryPlanEstimate]:
        out: list[RegionalQueryPlanEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_query_plan_estimate_store() -> RegionalQueryPlanEstimateStore:
    return MemoryRegionalQueryPlanEstimateStore(items={}, order=[])


@dataclass
class CachedRegionalQueryPlanEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalQueryPlanEstimateStore
    entries: dict[str, RegionalQueryPlanEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalQueryPlanEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalQueryPlanEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalQueryPlanEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalQueryPlanEstimate]:
        return self.inner.list()


def new_cached_regional_query_plan_estimate_store(
    inner: MemoryRegionalQueryPlanEstimateStore,
    ttl: int,
    clock: Clock,
) -> RegionalQueryPlanEstimateStore:
    return CachedRegionalQueryPlanEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalQueryPlanEstimateQuery:
    """Selects regional query plan estimates. Empty fields match all."""

    name: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalQueryPlanEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalQueryPlanEstimate]) -> list[RegionalQueryPlanEstimate]:
        matched: list[RegionalQueryPlanEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_query_plan_estimates(
    store: RegionalQueryPlanEstimateStore,
    query: RegionalQueryPlanEstimateQuery,
) -> list[RegionalQueryPlanEstimate]:
    return query.apply(store.list())


@dataclass
class RegionalQueryPlanEstimateView:
    """How screens and exports show a regional query plan estimate."""

    code: str
    name: str
    drift: str
    currency: str
    description_text: str
    bytes_scanned: str
    ceiling: str
    status_label: str


def to_regional_query_plan_estimate_view(item: RegionalQueryPlanEstimate) -> RegionalQueryPlanEstimateView:
    return RegionalQueryPlanEstimateView(
        code=item.code,
        name=item.name,
        drift=format(item.drift, ".2f"),
        currency=item.currency,
        description_text=item.description,
        bytes_scanned=str(item.bytes_scanned),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_query_plan_estimate_views(
    items: list[RegionalQueryPlanEstimate],
) -> list[RegionalQueryPlanEstimateView]:
    views: list[RegionalQueryPlanEstimateView] = []
    for item in items:
        views.append(to_regional_query_plan_estimate_view(item))
    return views


def sum_regional_query_plan_estimate_view(view: RegionalQueryPlanEstimateView) -> float:
    parsed_drift = float(view.drift)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_ceiling = float(view.ceiling)
    return parsed_drift + float(parsed_bytes_scanned) + parsed_ceiling


@dataclass
class RegionalQueryPlanEstimateWorkflow:
    """Moves regional query plan estimates through their life cycle and keeps a journal of what it did."""

    store: RegionalQueryPlanEstimateStore
    validator: RegionalQueryPlanEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional query plan estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalQueryPlanEstimateStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional query plan estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalQueryPlanEstimateStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_regional_query_plan_estimate_workflow(
    store: RegionalQueryPlanEstimateStore,
    clock: Clock,
) -> RegionalQueryPlanEstimateWorkflow:
    return RegionalQueryPlanEstimateWorkflow(
        store=store,
        validator=default_regional_query_plan_estimate_validator(),
        clock=clock,
        journal=[],
    )


def classify_regional_query_plan_estimate(score: float) -> str:
    """Names the band a regional query plan estimate score falls in."""
    if score < 19.7:
        return "elevated"
    if score < 47.3:
        return "critical"
    if score < 57.7:
        return "high"
    if score < 92.0:
        return "ok"
    return "medium"


def merge_regional_query_plan_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_regional_query_plan_estimate_code(code: str) -> str:
    """Puts a regional query plan estimate code in its canonical RQPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RQPE-"):
        return clean
    return f"RQPE-{clean.replace(' ', '-')}"


def summarize_primary_join_path_templates_for_estimate(items: list[PrimaryJoinPathTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_regional_query_plan_estimates_from_template(
    items: list[PrimaryJoinPathTemplate],
) -> list[RegionalQueryPlanEstimate]:
    out: list[RegionalQueryPlanEstimate] = []
    for item in items:
        derived = new_regional_query_plan_estimate(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_regional_query_plan_estimate(item: RegionalQueryPlanEstimate) -> str:
    return default_join_path_review_bucket(item.adjusted_total())
