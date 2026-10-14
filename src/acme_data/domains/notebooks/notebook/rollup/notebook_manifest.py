"""Notebook manifests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class NotebookManifestStatus(StrEnum):
    """Where a notebook manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class NotebookManifest:
    """A notebook manifest as the notebook team keeps it."""

    code: str
    title: str
    minimum: float
    category: str
    locale: str
    phone: str
    null_ratio: float
    job_id: str
    threshold: float
    status: NotebookManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: NotebookManifestStatus) -> bool:
        match self.status:
            case NotebookManifestStatus.REQUESTED:
                return next_ == NotebookManifestStatus.GRANTED
            case NotebookManifestStatus.GRANTED:
                match next_:
                    case NotebookManifestStatus.EXPIRED:
                        return True
                return False
            case NotebookManifestStatus.REVOKED:
                match next_:
                    case NotebookManifestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_load(self) -> float:
        return round(self.null_ratio + self.threshold, 2)

    def copy(self) -> NotebookManifest:
        return NotebookManifest(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            category=self.category,
            locale=self.locale,
            phone=self.phone,
            null_ratio=self.null_ratio,
            job_id=self.job_id,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_notebook_manifest(code: str, title: str) -> NotebookManifest:
    """Starts a notebook manifest in status requested."""
    return NotebookManifest(
        code=code,
        title=title,
        minimum=0.0,
        category="",
        locale="",
        phone="",
        null_ratio=0.0,
        job_id="",
        threshold=0.0,
        status=NotebookManifestStatus.REQUESTED,
    )


class NotebookManifestRule(Protocol):
    """A rule a notebook manifest must pass. Check returns its problems, or none."""

    def check(self, item: NotebookManifest) -> list[str]: ...


@dataclass
class NotebookManifestRequiredCodeRule:
    message: str

    def check(self, item: NotebookManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookManifestCodeLengthRule:
    max_length: int

    def check(self, item: NotebookManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookManifestRequiredCategoryRule:
    message: str

    def check(self, item: NotebookManifest) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookManifestValidator:
    """Runs every rule of a notebook manifest."""

    rules: list[NotebookManifestRule]

    def validate(self, item: NotebookManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_manifest_validator() -> NotebookManifestValidator:
    return NotebookManifestValidator(
        rules=[NotebookManifestRequiredCodeRule(message="notebook manifest needs a value"), NotebookManifestCodeLengthRule(max_length=80), NotebookManifestRequiredCategoryRule(message="notebook manifest needs a value")],
    )


class NotebookManifestStore(Protocol):
    """Keeps notebook manifests by code."""

    def find(self, code: str) -> NotebookManifest | None: ...

    def save(self, item: NotebookManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookManifest]: ...


@dataclass
class MemoryNotebookManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookManifest]
    order: list[str]

    def find(self, code: str) -> NotebookManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookManifest) -> None:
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

    def list(self) -> list[NotebookManifest]:
        out: list[NotebookManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_manifest_store() -> NotebookManifestStore:
    return MemoryNotebookManifestStore(items={}, order=[])


@dataclass
class CachedNotebookManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookManifestStore
    entries: dict[str, NotebookManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookManifest]:
        return self.inner.list()


def new_cached_notebook_manifest_store(
    inner: MemoryNotebookManifestStore,
    ttl: int,
    clock: Clock,
) -> NotebookManifestStore:
    return CachedNotebookManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookManifestQuery:
    """Selects notebook manifests. Empty fields match all."""

    category: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookManifest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookManifest]) -> list[NotebookManifest]:
        matched: list[NotebookManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_manifests(store: NotebookManifestStore, query: NotebookManifestQuery) -> list[NotebookManifest]:
    return query.apply(store.list())


class NotebookManifestStep(Protocol):
    """One step of the notebook manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookManifest, value: float) -> float: ...


@dataclass
class CapNotebookManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedNotebookManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentNotebookManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryNotebookManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: NotebookManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class NotebookManifestEngine:
    """Runs the notebook manifest steps in order and keeps a trace of each."""

    steps: list[NotebookManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: NotebookManifest) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[NotebookManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_notebook_manifest_engine(flags: Registry) -> NotebookManifestEngine:
    return NotebookManifestEngine(
        steps=[CapNotebookManifestAdjuster(cap=24961.0), FlaggedNotebookManifestAdjuster(flags=flags, flag="notebook-manifest-regional", percent=-8.3), PercentNotebookManifestAdjuster(percent=-10.9), CategoryNotebookManifestAdjuster(factors={"west": 1.02})],
        trace=[],
        floor=3.6,
        ceiling=41609.9,
    )


@dataclass
class NotebookManifestView:
    """How screens and exports show a notebook manifest."""

    code_text: str
    title: str
    minimum: str
    category: str
    locale_text: str
    phone: str
    null_ratio_text: str
    job_id_text: str
    threshold_text: str
    status_label: str


def to_notebook_manifest_view(item: NotebookManifest) -> NotebookManifestView:
    return NotebookManifestView(
        code_text=item.code,
        title=truncate(item.title, 120),
        minimum=format(item.minimum, ".2f"),
        category=item.category,
        locale_text=item.locale,
        phone=item.phone,
        null_ratio_text=format(item.null_ratio, ".2f"),
        job_id_text=truncate(item.job_id, 40),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_manifest_views(items: list[NotebookManifest]) -> list[NotebookManifestView]:
    views: list[NotebookManifestView] = []
    for item in items:
        views.append(to_notebook_manifest_view(item))
    return views


def sum_notebook_manifest_view(view: NotebookManifestView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_threshold = float(view.threshold_text)
    return parsed_minimum + parsed_null_ratio + parsed_threshold


def probe_notebook_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def notebook_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54819.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54819.0:
            break
        spent += amount
        accepted += 1
    return accepted


def notebook_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def notebook_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
