"""Deployment baselines: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DeploymentBaselineStatus(StrEnum):
    """Where a deployment baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentBaseline:
    """One deployment baseline, with what the planners need to act on it."""

    code: str
    title: str
    discount: float
    accuracy: float
    bytes_scanned: int
    description: str
    contact_email: str
    job_id: str
    status: DeploymentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentBaselineStatus) -> bool:
        match self.status:
            case DeploymentBaselineStatus.NEW:
                return next_ == DeploymentBaselineStatus.RUNNING
            case DeploymentBaselineStatus.QUEUED:
                return next_ == DeploymentBaselineStatus.RUNNING or next_ == DeploymentBaselineStatus.DONE
            case DeploymentBaselineStatus.RUNNING:
                match next_:
                    case DeploymentBaselineStatus.FAILED:
                        return True
                return False
            case DeploymentBaselineStatus.DONE:
                match next_:
                    case DeploymentBaselineStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_exposure(self) -> float:
        return round(self.accuracy * float(self.bytes_scanned), 2)

    def copy(self) -> DeploymentBaseline:
        return DeploymentBaseline(
            code=self.code,
            title=self.title,
            discount=self.discount,
            accuracy=self.accuracy,
            bytes_scanned=self.bytes_scanned,
            description=self.description,
            contact_email=self.contact_email,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_deployment_baseline(code: str, title: str) -> DeploymentBaseline:
    """Starts a deployment baseline in status new."""
    return DeploymentBaseline(
        code=code,
        title=title,
        discount=0.0,
        accuracy=0.0,
        bytes_scanned=0,
        description="",
        contact_email="",
        job_id="",
        status=DeploymentBaselineStatus.NEW,
    )


class DeploymentBaselineRule(Protocol):
    """A rule a deployment baseline must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentBaseline) -> list[str]: ...


@dataclass
class DeploymentBaselineContactEmailLengthRule:
    max_length: int

    def check(self, item: DeploymentBaseline) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentBaselineTitleLengthRule:
    max_length: int

    def check(self, item: DeploymentBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentBaselineDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentBaseline) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class DeploymentBaselineCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentBaselineRequiredCodeRule:
    message: str

    def check(self, item: DeploymentBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentBaselineValidator:
    """Runs every rule of a deployment baseline."""

    rules: list[DeploymentBaselineRule]

    def validate(self, item: DeploymentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_baseline_validator() -> DeploymentBaselineValidator:
    return DeploymentBaselineValidator(
        rules=[DeploymentBaselineContactEmailLengthRule(max_length=120), DeploymentBaselineTitleLengthRule(max_length=255), DeploymentBaselineDiscountRangeRule(min=5.0, max=4635.7), DeploymentBaselineCodePrefixRule(prefix="ACM"), DeploymentBaselineRequiredCodeRule(message="deployment baseline needs an entry")],
    )


class DeploymentBaselineStore(Protocol):
    """Keeps deployment baselines by code."""

    def find(self, code: str) -> DeploymentBaseline | None: ...

    def save(self, item: DeploymentBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentBaseline]: ...


@dataclass
class MemoryDeploymentBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentBaseline]
    order: list[str]

    def find(self, code: str) -> DeploymentBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentBaseline) -> None:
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

    def list(self) -> list[DeploymentBaseline]:
        out: list[DeploymentBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_baseline_store() -> DeploymentBaselineStore:
    return MemoryDeploymentBaselineStore(items={}, order=[])


@dataclass
class CachedDeploymentBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentBaselineStore
    entries: dict[str, DeploymentBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentBaseline]:
        return self.inner.list()


def new_cached_deployment_baseline_store(
    inner: MemoryDeploymentBaselineStore,
    ttl: int,
    clock: Clock,
) -> DeploymentBaselineStore:
    return CachedDeploymentBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentBaselineQuery:
    """Selects deployment baselines. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentBaseline]) -> list[DeploymentBaseline]:
        matched: list[DeploymentBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_baselines(
    store: DeploymentBaselineStore,
    query: DeploymentBaselineQuery,
) -> list[DeploymentBaseline]:
    return query.apply(store.list())


class DeploymentBaselineAdjuster(Protocol):
    """One step of the deployment baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentBaseline, value: float) -> float: ...


@dataclass
class MinimumDeploymentBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDeploymentBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleDeploymentBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DeploymentBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDeploymentBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDeploymentBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentBaselineEngine:
    """Runs the deployment baseline steps in order and keeps a trace of each."""

    steps: list[DeploymentBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeploymentBaseline) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_deployment_baseline_engine(flags: Registry) -> DeploymentBaselineEngine:
    return DeploymentBaselineEngine(
        steps=[MinimumDeploymentBaselineAdjuster(minimum=32.3), PercentDeploymentBaselineAdjuster(percent=-24.6), TitleDeploymentBaselineAdjuster(factors={"south": 1.23, "retail": 1.06, "north": 1.2}), RoundingDeploymentBaselineAdjuster(step=0.1), FlaggedDeploymentBaselineAdjuster(flags=flags, flag="deployment-baseline-weighted", percent=-3.9)],
        trace=[],
        floor=0.9,
        ceiling=81367.2,
    )


@dataclass
class DeploymentBaselineView:
    """How screens and exports show a deployment baseline."""

    code: str
    title_text: str
    discount: str
    accuracy_text: str
    bytes_scanned: str
    description_text: str
    contact_email: str
    job_id: str
    status_label: str


def to_deployment_baseline_view(item: DeploymentBaseline) -> DeploymentBaselineView:
    return DeploymentBaselineView(
        code=item.code,
        title_text=item.title,
        discount=format(item.discount, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        description_text=item.description,
        contact_email=truncate(item.contact_email, 40),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_baseline_views(items: list[DeploymentBaseline]) -> list[DeploymentBaselineView]:
    views: list[DeploymentBaselineView] = []
    for item in items:
        views.append(to_deployment_baseline_view(item))
    return views


def sum_deployment_baseline_view(view: DeploymentBaselineView) -> float:
    parsed_discount = float(view.discount)
    parsed_accuracy = float(view.accuracy_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_discount + parsed_accuracy + float(parsed_bytes_scanned)


@dataclass
class DeploymentBaselineService:
    """Moves deployment baselines through their life cycle and keeps a journal of what it did."""

    store: DeploymentBaselineStore
    validator: DeploymentBaselineValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentBaselineStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentBaselineStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment baseline {code} not found")
        result = self.engine.price(item)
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


def new_deployment_baseline_service(
    store: DeploymentBaselineStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentBaselineService:
    return DeploymentBaselineService(
        store=store,
        validator=default_deployment_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_baseline_engine(flags),
    )


def deployment_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def deployment_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_deployment_baseline_code(code: str) -> str:
    """Puts a deployment baseline code in its canonical DB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DB-"):
        return clean
    return f"DB-{clean.replace(' ', '-')}"
