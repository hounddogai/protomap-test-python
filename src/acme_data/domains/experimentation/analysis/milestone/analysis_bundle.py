"""Analysis bundles: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class AnalysisBundleStatus(StrEnum):
    """Where a analysis bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AnalysisBundle:
    """A analysis bundle. Its code is unique within a tenant."""

    code: str
    name: str
    discount: float
    notes: str
    null_ratio: float
    version: int
    maximum: float
    job_id: str
    phone: str
    attempts: int
    freshness_hours: int
    status: AnalysisBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AnalysisBundleStatus) -> bool:
        match self.status:
            case AnalysisBundleStatus.IDLE:
                match next_:
                    case AnalysisBundleStatus.READY | AnalysisBundleStatus.DRAINING:
                        return True
                return False
            case AnalysisBundleStatus.WARMING:
                return next_ == AnalysisBundleStatus.READY or next_ == AnalysisBundleStatus.DRAINING
            case AnalysisBundleStatus.READY:
                match next_:
                    case AnalysisBundleStatus.DRAINING:
                        return True
                return False
            case AnalysisBundleStatus.DRAINING:
                return next_ == AnalysisBundleStatus.STOPPED
        return False

    def move_to(self, next_: AnalysisBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_value(self) -> float:
        return round(self.maximum * float(self.freshness_hours), 2)

    def copy(self) -> AnalysisBundle:
        return AnalysisBundle(
            code=self.code,
            name=self.name,
            discount=self.discount,
            notes=self.notes,
            null_ratio=self.null_ratio,
            version=self.version,
            maximum=self.maximum,
            job_id=self.job_id,
            phone=self.phone,
            attempts=self.attempts,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_analysis_bundle(code: str, name: str) -> AnalysisBundle:
    """Starts a analysis bundle in status idle."""
    return AnalysisBundle(
        code=code,
        name=name,
        discount=0.0,
        notes="",
        null_ratio=0.0,
        version=0,
        maximum=0.0,
        job_id="",
        phone="",
        attempts=0,
        freshness_hours=0,
        status=AnalysisBundleStatus.IDLE,
    )


class AnalysisBundleRule(Protocol):
    """A rule a analysis bundle must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisBundle) -> list[str]: ...


@dataclass
class AnalysisBundleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisBundle) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class AnalysisBundleRequiredJobIdRule:
    message: str

    def check(self, item: AnalysisBundle) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisBundleNameLengthRule:
    max_length: int

    def check(self, item: AnalysisBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisBundleRequiredNotesRule:
    message: str

    def check(self, item: AnalysisBundle) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisBundleVersionRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisBundle) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisBundleValidator:
    """Runs every rule of a analysis bundle."""

    rules: list[AnalysisBundleRule]

    def validate(self, item: AnalysisBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_bundle_validator() -> AnalysisBundleValidator:
    return AnalysisBundleValidator(
        rules=[AnalysisBundleMaximumRangeRule(min=9.3, max=668.0), AnalysisBundleRequiredJobIdRule(message="analysis bundle needs a value"), AnalysisBundleNameLengthRule(max_length=32), AnalysisBundleRequiredNotesRule(message="analysis bundle needs an entry"), AnalysisBundleVersionRangeRule(min=120, max=3600)],
    )


class AnalysisBundleStore(Protocol):
    """Keeps analysis bundles by code."""

    def find(self, code: str) -> AnalysisBundle | None: ...

    def save(self, item: AnalysisBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisBundle]: ...


@dataclass
class MemoryAnalysisBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisBundle]
    order: list[str]

    def find(self, code: str) -> AnalysisBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisBundle) -> None:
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

    def list(self) -> list[AnalysisBundle]:
        out: list[AnalysisBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_bundle_store() -> AnalysisBundleStore:
    return MemoryAnalysisBundleStore(items={}, order=[])


@dataclass
class CachedAnalysisBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisBundleStore
    entries: dict[str, AnalysisBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisBundle]:
        return self.inner.list()


def new_cached_analysis_bundle_store(
    inner: MemoryAnalysisBundleStore,
    ttl: int,
    clock: Clock,
) -> AnalysisBundleStore:
    return CachedAnalysisBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisBundleQuery:
    """Selects analysis bundles. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisBundle]) -> list[AnalysisBundle]:
        matched: list[AnalysisBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_bundles(store: AnalysisBundleStore, query: AnalysisBundleQuery) -> list[AnalysisBundle]:
    return query.apply(store.list())


@dataclass
class AnalysisBundleView:
    """How screens and exports show a analysis bundle."""

    code: str
    name_text: str
    discount: str
    notes: str
    null_ratio: str
    version: str
    maximum: str
    job_id_text: str
    phone_text: str
    attempts_text: str
    freshness_hours: str
    status_label: str


def to_analysis_bundle_view(item: AnalysisBundle) -> AnalysisBundleView:
    return AnalysisBundleView(
        code=item.code,
        name_text=item.name,
        discount=format(item.discount, ".2f"),
        notes=item.notes,
        null_ratio=format(item.null_ratio, ".2f"),
        version=str(item.version),
        maximum=format(item.maximum, ".2f"),
        job_id_text=item.job_id,
        phone_text=item.phone,
        attempts_text=str(item.attempts),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_bundle_views(items: list[AnalysisBundle]) -> list[AnalysisBundleView]:
    views: list[AnalysisBundleView] = []
    for item in items:
        views.append(to_analysis_bundle_view(item))
    return views


def sum_analysis_bundle_view(view: AnalysisBundleView) -> float:
    parsed_discount = float(view.discount)
    parsed_null_ratio = float(view.null_ratio)
    parsed_version = int(view.version)
    return parsed_discount + parsed_null_ratio + float(parsed_version)


def analysis_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18386.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18386.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_analysis_bundle_code(code: str) -> str:
    """Puts a analysis bundle code in its canonical AB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AB-"):
        return clean
    return f"AB-{clean.replace(' ', '-')}"


def analysis_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
