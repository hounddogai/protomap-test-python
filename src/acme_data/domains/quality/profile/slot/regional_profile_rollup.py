"""Regional profile rollups: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.digest.lenient_rule_set_exception import LenientRuleSetException
from acme_data.domains.quality.rule_set.digest.rule_set_digest import classify_rule_set_digest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class RegionalProfileRollupStatus(StrEnum):
    """Where a regional profile rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalProfileRollup:
    """The record of a regional profile rollup and its current status."""

    code: str
    label: str
    bytes_scanned: int
    dataset_id: str
    batch_size: int
    archived: bool
    name: str
    status: RegionalProfileRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalProfileRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalProfileRollupStatus) -> bool:
        match self.status:
            case RegionalProfileRollupStatus.NEW:
                match next_:
                    case RegionalProfileRollupStatus.FAILED:
                        return True
                return False
            case RegionalProfileRollupStatus.QUEUED:
                return next_ == RegionalProfileRollupStatus.DONE
            case RegionalProfileRollupStatus.RUNNING:
                match next_:
                    case RegionalProfileRollupStatus.DONE:
                        return True
                return False
            case RegionalProfileRollupStatus.DONE:
                return next_ == RegionalProfileRollupStatus.FAILED
        return False

    def move_to(self, next_: RegionalProfileRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional profile rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.batch_size) + float(self.bytes_scanned), 2)

    def copy(self) -> RegionalProfileRollup:
        return RegionalProfileRollup(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            dataset_id=self.dataset_id,
            batch_size=self.batch_size,
            archived=self.archived,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_profile_rollup(code: str, label: str) -> RegionalProfileRollup:
    """Starts a regional profile rollup in status new."""
    return RegionalProfileRollup(
        code=code,
        label=label,
        bytes_scanned=0,
        dataset_id="",
        batch_size=0,
        archived=False,
        name="",
        status=RegionalProfileRollupStatus.NEW,
    )


class RegionalProfileRollupRule(Protocol):
    """A rule a regional profile rollup must pass. Check returns its problems, or none."""

    def check(self, item: RegionalProfileRollup) -> list[str]: ...


@dataclass
class RegionalProfileRollupDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalProfileRollup) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalProfileRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalProfileRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class RegionalProfileRollupLabelLengthRule:
    max_length: int

    def check(self, item: RegionalProfileRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalProfileRollupCodeLengthRule:
    max_length: int

    def check(self, item: RegionalProfileRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalProfileRollupArchivedGuardRule:
    limit: int

    def check(self, item: RegionalProfileRollup) -> list[str]:
        if item.archived and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while archived"]
        return []


@dataclass
class RegionalProfileRollupRequiredCodeRule:
    message: str

    def check(self, item: RegionalProfileRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalProfileRollupValidator:
    """Runs every rule of a regional profile rollup."""

    rules: list[RegionalProfileRollupRule]

    def validate(self, item: RegionalProfileRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalProfileRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalProfileRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_profile_rollup_validator() -> RegionalProfileRollupValidator:
    return RegionalProfileRollupValidator(
        rules=[RegionalProfileRollupDatasetIdLengthRule(max_length=80), RegionalProfileRollupAllowedCodeRule(allowed=["strict", "manual", "rolling"]), RegionalProfileRollupLabelLengthRule(max_length=64), RegionalProfileRollupCodeLengthRule(max_length=86400), RegionalProfileRollupArchivedGuardRule(limit=16), RegionalProfileRollupRequiredCodeRule(message="regional profile rollup needs an entry")],
    )


class RegionalProfileRollupStore(Protocol):
    """Keeps regional profile rollups by code."""

    def find(self, code: str) -> RegionalProfileRollup | None: ...

    def save(self, item: RegionalProfileRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalProfileRollup]: ...


@dataclass
class MemoryRegionalProfileRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalProfileRollup]
    order: list[str]

    def find(self, code: str) -> RegionalProfileRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalProfileRollup) -> None:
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

    def list(self) -> list[RegionalProfileRollup]:
        out: list[RegionalProfileRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_profile_rollup_store() -> RegionalProfileRollupStore:
    return MemoryRegionalProfileRollupStore(items={}, order=[])


@dataclass
class CachedRegionalProfileRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalProfileRollupStore
    entries: dict[str, RegionalProfileRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalProfileRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalProfileRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalProfileRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalProfileRollup]:
        return self.inner.list()


def new_cached_regional_profile_rollup_store(
    inner: MemoryRegionalProfileRollupStore,
    ttl: int,
    clock: Clock,
) -> RegionalProfileRollupStore:
    return CachedRegionalProfileRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalProfileRollupQuery:
    """Selects regional profile rollups. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalProfileRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalProfileRollup]) -> list[RegionalProfileRollup]:
        matched: list[RegionalProfileRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_profile_rollups(
    store: RegionalProfileRollupStore,
    query: RegionalProfileRollupQuery,
) -> list[RegionalProfileRollup]:
    return query.apply(store.list())


class RegionalProfileRollupFactor(Protocol):
    """One step of the regional profile rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalProfileRollup, value: float) -> float: ...


@dataclass
class PercentRegionalProfileRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalProfileRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalProfileRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalProfileRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalProfileRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalProfileRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalProfileRollupEngine:
    """Runs the regional profile rollup steps in order and keeps a trace of each."""

    steps: list[RegionalProfileRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalProfileRollup) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalProfileRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_profile_rollup_engine(flags: Registry) -> RegionalProfileRollupEngine:
    return RegionalProfileRollupEngine(
        steps=[PercentRegionalProfileRollupAdjuster(percent=-20.1), CapRegionalProfileRollupAdjuster(cap=4652.0), FlaggedRegionalProfileRollupAdjuster(flags=flags, flag="regional-profile-rollup-capped", percent=-3.2)],
        trace=[],
        floor=0.8,
        ceiling=23913.7,
    )


@dataclass
class RegionalProfileRollupView:
    """How screens and exports show a regional profile rollup."""

    code: str
    label: str
    bytes_scanned: str
    dataset_id: str
    batch_size_text: str
    archived: str
    name: str
    status_label: str


def to_regional_profile_rollup_view(item: RegionalProfileRollup) -> RegionalProfileRollupView:
    return RegionalProfileRollupView(
        code=truncate(item.code, 64),
        label=item.label,
        bytes_scanned=str(item.bytes_scanned),
        dataset_id=truncate(item.dataset_id, 64),
        batch_size_text=str(item.batch_size),
        archived=f"{item.archived}",
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_regional_profile_rollup_views(items: list[RegionalProfileRollup]) -> list[RegionalProfileRollupView]:
    views: list[RegionalProfileRollupView] = []
    for item in items:
        views.append(to_regional_profile_rollup_view(item))
    return views


def sum_regional_profile_rollup_view(view: RegionalProfileRollupView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_bytes_scanned) + float(parsed_batch_size)


def regional_profile_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27537.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27537.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_regional_profile_rollup_code(code: str) -> str:
    """Puts a regional profile rollup code in its canonical RPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPR-"):
        return clean
    return f"RPR-{clean.replace(' ', '-')}"


def merge_regional_profile_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_profile_rollup(score: float) -> str:
    """Names the band a regional profile rollup score falls in."""
    if score < 31.2:
        return "low"
    if score < 47.1:
        return "critical"
    if score < 87.3:
        return "high"
    return "elevated"


def summarize_lenient_rule_set_exceptions_for_rollup(items: list[LenientRuleSetException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_regional_profile_rollups_from_exception(
    items: list[LenientRuleSetException],
) -> list[RegionalProfileRollup]:
    out: list[RegionalProfileRollup] = []
    for item in items:
        derived = new_regional_profile_rollup(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_regional_profile_rollup(item: RegionalProfileRollup) -> str:
    return classify_rule_set_digest(item.effective_volume())
