"""Evaluation forecasts: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class EvaluationForecastStatus(StrEnum):
    """Where a evaluation forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationForecast:
    """A evaluation forecast as the evaluation team keeps it."""

    code: str
    title: str
    external_ref: str
    tags: list[str]
    region: str
    dataset_id: str
    score: float
    visible: bool
    status: EvaluationForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationForecastStatus) -> bool:
        match self.status:
            case EvaluationForecastStatus.NEW:
                match next_:
                    case EvaluationForecastStatus.QUEUED | EvaluationForecastStatus.DONE:
                        return True
                return False
            case EvaluationForecastStatus.QUEUED:
                return next_ == EvaluationForecastStatus.DONE or next_ == EvaluationForecastStatus.FAILED
            case EvaluationForecastStatus.RUNNING:
                return next_ == EvaluationForecastStatus.DONE
            case EvaluationForecastStatus.DONE:
                return next_ == EvaluationForecastStatus.FAILED
        return False

    def move_to(self, next_: EvaluationForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> EvaluationForecast:
        return EvaluationForecast(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            tags=self.tags,
            region=self.region,
            dataset_id=self.dataset_id,
            score=self.score,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_evaluation_forecast(code: str, title: str) -> EvaluationForecast:
    """Starts a evaluation forecast in status new."""
    return EvaluationForecast(
        code=code,
        title=title,
        external_ref="",
        tags=[],
        region="",
        dataset_id="",
        score=0.0,
        visible=False,
        status=EvaluationForecastStatus.NEW,
    )


class EvaluationForecastRule(Protocol):
    """A rule a evaluation forecast must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationForecast) -> list[str]: ...


@dataclass
class EvaluationForecastRequiredExternalRefRule:
    message: str

    def check(self, item: EvaluationForecast) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationForecastRegionLengthRule:
    max_length: int

    def check(self, item: EvaluationForecast) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationForecastRequiredCodeRule:
    message: str

    def check(self, item: EvaluationForecast) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationForecastTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: EvaluationForecast) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class EvaluationForecastValidator:
    """Runs every rule of a evaluation forecast."""

    rules: list[EvaluationForecastRule]

    def validate(self, item: EvaluationForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_forecast_validator() -> EvaluationForecastValidator:
    return EvaluationForecastValidator(
        rules=[EvaluationForecastRequiredExternalRefRule(message="evaluation forecast needs this field"), EvaluationForecastRegionLengthRule(max_length=64), EvaluationForecastRequiredCodeRule(message="evaluation forecast needs this field"), EvaluationForecastTagsLimitRule(max_count=32, banned=["adaptive"])],
    )


class EvaluationForecastStore(Protocol):
    """Keeps evaluation forecasts by code."""

    def find(self, code: str) -> EvaluationForecast | None: ...

    def save(self, item: EvaluationForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationForecast]: ...


@dataclass
class MemoryEvaluationForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationForecast]
    order: list[str]

    def find(self, code: str) -> EvaluationForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationForecast) -> None:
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

    def list(self) -> list[EvaluationForecast]:
        out: list[EvaluationForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_forecast_store() -> EvaluationForecastStore:
    return MemoryEvaluationForecastStore(items={}, order=[])


@dataclass
class CachedEvaluationForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationForecastStore
    entries: dict[str, EvaluationForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationForecast]:
        return self.inner.list()


def new_cached_evaluation_forecast_store(
    inner: MemoryEvaluationForecastStore,
    ttl: int,
    clock: Clock,
) -> EvaluationForecastStore:
    return CachedEvaluationForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationForecastQuery:
    """Selects evaluation forecasts. Empty fields match all."""

    region: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationForecast) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationForecast]) -> list[EvaluationForecast]:
        matched: list[EvaluationForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_forecasts(
    store: EvaluationForecastStore,
    query: EvaluationForecastQuery,
) -> list[EvaluationForecast]:
    return query.apply(store.list())


class EvaluationForecastFactor(Protocol):
    """One step of the evaluation forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationForecast, value: float) -> float: ...


@dataclass
class RegionEvaluationForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: EvaluationForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredEvaluationForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingEvaluationForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class EvaluationForecastScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: EvaluationForecast, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class EvaluationForecastEngine:
    """Runs the evaluation forecast steps in order and keeps a trace of each."""

    steps: list[EvaluationForecastFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationForecast) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_forecast_engine() -> EvaluationForecastEngine:
    return EvaluationForecastEngine(
        steps=[RegionEvaluationForecastAdjuster(factors={"central": 0.97, "online": 0.84}), TieredEvaluationForecastAdjuster(bounds=[3340.0, 6251.0, 9410.0], rates=[1.14, 0.85, 0.82]), RoundingEvaluationForecastAdjuster(step=1.0), EvaluationForecastScoreOffsetAdjuster(weight=1.55)],
        trace=[],
        floor=4.0,
        ceiling=23670.5,
    )


@dataclass
class EvaluationForecastView:
    """How screens and exports show a evaluation forecast."""

    code: str
    title: str
    external_ref_text: str
    region_text: str
    dataset_id: str
    score_text: str
    visible: str
    status_label: str


def to_evaluation_forecast_view(item: EvaluationForecast) -> EvaluationForecastView:
    return EvaluationForecastView(
        code=item.code,
        title=item.title,
        external_ref_text=truncate(item.external_ref, 120),
        region_text=item.region,
        dataset_id=truncate(item.dataset_id, 80),
        score_text=format(item.score, ".2f"),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_forecast_views(items: list[EvaluationForecast]) -> list[EvaluationForecastView]:
    views: list[EvaluationForecastView] = []
    for item in items:
        views.append(to_evaluation_forecast_view(item))
    return views


def sum_evaluation_forecast_view(view: EvaluationForecastView) -> float:
    parsed_score = float(view.score_text)
    return parsed_score


@dataclass
class EvaluationForecastDesk:
    """Moves evaluation forecasts through their life cycle and keeps a journal of what it did."""

    store: EvaluationForecastStore
    validator: EvaluationForecastValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationForecastEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationForecastStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationForecastStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation forecast {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_evaluation_forecast_desk(store: EvaluationForecastStore, clock: Clock) -> EvaluationForecastDesk:
    return EvaluationForecastDesk(
        store=store,
        validator=default_evaluation_forecast_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_forecast_engine(),
    )


def merge_evaluation_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_evaluation_forecast_code(code: str) -> str:
    """Puts a evaluation forecast code in its canonical EF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EF-"):
        return clean
    return f"EF-{clean.replace(' ', '-')}"


def evaluation_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22471.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22471.0:
            break
        spent += amount
        accepted += 1
    return accepted
