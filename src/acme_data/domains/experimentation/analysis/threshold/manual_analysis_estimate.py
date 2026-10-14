"""Manual analysis estimates: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ManualAnalysisEstimateStatus(StrEnum):
    """Where a manual analysis estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualAnalysisEstimate:
    """A manual analysis estimate as the analysis team keeps it."""

    code: str
    name: str
    summary: str
    score: float
    dataset_id: str
    channel: str
    threshold: float
    reviewer: str
    description: str
    title: str
    schema_version: int
    status: ManualAnalysisEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAnalysisEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualAnalysisEstimateStatus) -> bool:
        match self.status:
            case ManualAnalysisEstimateStatus.OPEN:
                match next_:
                    case ManualAnalysisEstimateStatus.RESOLVED | ManualAnalysisEstimateStatus.REOPENED:
                        return True
                return False
            case ManualAnalysisEstimateStatus.IN_REVIEW:
                return next_ == ManualAnalysisEstimateStatus.RESOLVED or next_ == ManualAnalysisEstimateStatus.ARCHIVED
            case ManualAnalysisEstimateStatus.RESOLVED:
                match next_:
                    case ManualAnalysisEstimateStatus.REOPENED | ManualAnalysisEstimateStatus.ARCHIVED:
                        return True
                return False
            case ManualAnalysisEstimateStatus.REOPENED:
                return next_ == ManualAnalysisEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualAnalysisEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual analysis estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_volume(self) -> float:
        return round(self.score - self.threshold, 2)

    def copy(self) -> ManualAnalysisEstimate:
        return ManualAnalysisEstimate(
            code=self.code,
            name=self.name,
            summary=self.summary,
            score=self.score,
            dataset_id=self.dataset_id,
            channel=self.channel,
            threshold=self.threshold,
            reviewer=self.reviewer,
            description=self.description,
            title=self.title,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_analysis_estimate(code: str, name: str) -> ManualAnalysisEstimate:
    """Starts a manual analysis estimate in status open."""
    return ManualAnalysisEstimate(
        code=code,
        name=name,
        summary="",
        score=0.0,
        dataset_id="",
        channel="",
        threshold=0.0,
        reviewer="",
        description="",
        title="",
        schema_version=0,
        status=ManualAnalysisEstimateStatus.OPEN,
    )


class ManualAnalysisEstimateRule(Protocol):
    """A rule a manual analysis estimate must pass. Check returns its problems, or none."""

    def check(self, item: ManualAnalysisEstimate) -> list[str]: ...


@dataclass
class ManualAnalysisEstimateRequiredNameRule:
    message: str

    def check(self, item: ManualAnalysisEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAnalysisEstimateScoreRangeRule:
    min: float
    max: float

    def check(self, item: ManualAnalysisEstimate) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualAnalysisEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ManualAnalysisEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualAnalysisEstimateNameLengthRule:
    max_length: int

    def check(self, item: ManualAnalysisEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualAnalysisEstimateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualAnalysisEstimate) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ManualAnalysisEstimateThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ManualAnalysisEstimate) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ManualAnalysisEstimateValidator:
    """Runs every rule of a manual analysis estimate."""

    rules: list[ManualAnalysisEstimateRule]

    def validate(self, item: ManualAnalysisEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualAnalysisEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAnalysisEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_analysis_estimate_validator() -> ManualAnalysisEstimateValidator:
    return ManualAnalysisEstimateValidator(
        rules=[ManualAnalysisEstimateRequiredNameRule(message="manual analysis estimate needs this field"), ManualAnalysisEstimateScoreRangeRule(min=6.7, max=3743.8), ManualAnalysisEstimateCodePrefixRule(prefix="REF"), ManualAnalysisEstimateNameLengthRule(max_length=16), ManualAnalysisEstimateSchemaVersionRangeRule(min=86400, max=86400), ManualAnalysisEstimateThresholdRangeRule(min=7.3, max=1963.1)],
    )


class ManualAnalysisEstimateStore(Protocol):
    """Keeps manual analysis estimates by code."""

    def find(self, code: str) -> ManualAnalysisEstimate | None: ...

    def save(self, item: ManualAnalysisEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAnalysisEstimate]: ...


@dataclass
class MemoryManualAnalysisEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAnalysisEstimate]
    order: list[str]

    def find(self, code: str) -> ManualAnalysisEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAnalysisEstimate) -> None:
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

    def list(self) -> list[ManualAnalysisEstimate]:
        out: list[ManualAnalysisEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_analysis_estimate_store() -> ManualAnalysisEstimateStore:
    return MemoryManualAnalysisEstimateStore(items={}, order=[])


@dataclass
class CachedManualAnalysisEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAnalysisEstimateStore
    entries: dict[str, ManualAnalysisEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAnalysisEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAnalysisEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAnalysisEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAnalysisEstimate]:
        return self.inner.list()


def new_cached_manual_analysis_estimate_store(
    inner: MemoryManualAnalysisEstimateStore,
    ttl: int,
    clock: Clock,
) -> ManualAnalysisEstimateStore:
    return CachedManualAnalysisEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAnalysisEstimateQuery:
    """Selects manual analysis estimates. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAnalysisEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAnalysisEstimate]) -> list[ManualAnalysisEstimate]:
        matched: list[ManualAnalysisEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_analysis_estimates(
    store: ManualAnalysisEstimateStore,
    query: ManualAnalysisEstimateQuery,
) -> list[ManualAnalysisEstimate]:
    return query.apply(store.list())


class ManualAnalysisEstimateFactor(Protocol):
    """One step of the manual analysis estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAnalysisEstimate, value: float) -> float: ...


@dataclass
class PercentManualAnalysisEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualAnalysisEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapManualAnalysisEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualAnalysisEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualAnalysisEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualAnalysisEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualAnalysisEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualAnalysisEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualAnalysisEstimateEngine:
    """Runs the manual analysis estimate steps in order and keeps a trace of each."""

    steps: list[ManualAnalysisEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualAnalysisEstimate) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ManualAnalysisEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_analysis_estimate_engine(flags: Registry) -> ManualAnalysisEstimateEngine:
    return ManualAnalysisEstimateEngine(
        steps=[PercentManualAnalysisEstimateAdjuster(percent=22.0), CapManualAnalysisEstimateAdjuster(cap=23219.0), FlaggedManualAnalysisEstimateAdjuster(flags=flags, flag="manual-analysis-estimate-capped", percent=-2.4), TieredManualAnalysisEstimateAdjuster(bounds=[1074.0, 2432.0], rates=[0.89, 0.98])],
        trace=[],
        floor=4.6,
        ceiling=86109.3,
    )


@dataclass
class ManualAnalysisEstimateView:
    """How screens and exports show a manual analysis estimate."""

    code: str
    name: str
    summary_text: str
    score: str
    dataset_id_text: str
    channel: str
    threshold: str
    reviewer: str
    description_text: str
    title: str
    schema_version_text: str
    status_label: str


def to_manual_analysis_estimate_view(item: ManualAnalysisEstimate) -> ManualAnalysisEstimateView:
    return ManualAnalysisEstimateView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 120),
        summary_text=truncate(item.summary, 120),
        score=format(item.score, ".2f"),
        dataset_id_text=item.dataset_id,
        channel=truncate(item.channel, 40),
        threshold=format(item.threshold, ".2f"),
        reviewer=item.reviewer,
        description_text=item.description,
        title=item.title,
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_manual_analysis_estimate_views(items: list[ManualAnalysisEstimate]) -> list[ManualAnalysisEstimateView]:
    views: list[ManualAnalysisEstimateView] = []
    for item in items:
        views.append(to_manual_analysis_estimate_view(item))
    return views


def sum_manual_analysis_estimate_view(view: ManualAnalysisEstimateView) -> float:
    parsed_score = float(view.score)
    parsed_threshold = float(view.threshold)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_score + parsed_threshold + float(parsed_schema_version)


@dataclass
class ManualAnalysisEstimateCoordinator:
    """Moves manual analysis estimates through their life cycle and keeps a journal of what it did."""

    store: ManualAnalysisEstimateStore
    validator: ManualAnalysisEstimateValidator
    clock: Clock
    journal: list[str]
    engine: ManualAnalysisEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAnalysisEstimateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAnalysisEstimateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual analysis estimate {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_manual_analysis_estimate_coordinator(
    store: ManualAnalysisEstimateStore,
    clock: Clock,
    flags: Registry,
) -> ManualAnalysisEstimateCoordinator:
    return ManualAnalysisEstimateCoordinator(
        store=store,
        validator=default_manual_analysis_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_analysis_estimate_engine(flags),
    )


def normalize_manual_analysis_estimate_code(code: str) -> str:
    """Puts a manual analysis estimate code in its canonical MAE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MAE-"):
        return clean
    return f"MAE-{clean.replace(' ', '-')}"


def classify_manual_analysis_estimate(score: float) -> str:
    """Names the band a manual analysis estimate score falls in."""
    if score < 35.3:
        return "critical"
    if score < 66.9:
        return "medium"
    if score < 84.6:
        return "low"
    return "elevated"


def manual_analysis_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
