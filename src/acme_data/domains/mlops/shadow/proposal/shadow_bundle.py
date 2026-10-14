"""Shadow bundles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ShadowBundleStatus(StrEnum):
    """Where a shadow bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ShadowBundle:
    """The record of a shadow bundle and its current status."""

    code: str
    title: str
    quantity: int
    tags: list[str]
    priority: int
    owner_id: str
    version: int
    job_id: str
    null_ratio: float
    visible: bool
    ceiling: float
    status: ShadowBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ShadowBundleStatus) -> bool:
        match self.status:
            case ShadowBundleStatus.PROPOSED:
                match next_:
                    case ShadowBundleStatus.REJECTED | ShadowBundleStatus.WITHDRAWN:
                        return True
                return False
            case ShadowBundleStatus.APPROVED:
                match next_:
                    case ShadowBundleStatus.WITHDRAWN:
                        return True
                return False
            case ShadowBundleStatus.REJECTED:
                return next_ == ShadowBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: ShadowBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'shadow bundle'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.quantity) - float(self.version), 2)

    def copy(self) -> ShadowBundle:
        return ShadowBundle(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            tags=self.tags,
            priority=self.priority,
            owner_id=self.owner_id,
            version=self.version,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            visible=self.visible,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_shadow_bundle(code: str, title: str) -> ShadowBundle:
    """Starts a shadow bundle in status proposed."""
    return ShadowBundle(
        code=code,
        title=title,
        quantity=0,
        tags=[],
        priority=0,
        owner_id="",
        version=0,
        job_id="",
        null_ratio=0.0,
        visible=False,
        ceiling=0.0,
        status=ShadowBundleStatus.PROPOSED,
    )


class ShadowBundleRule(Protocol):
    """A rule a shadow bundle must pass. Check returns its problems, or none."""

    def check(self, item: ShadowBundle) -> list[str]: ...


@dataclass
class ShadowBundleCodePrefixRule:
    prefix: str

    def check(self, item: ShadowBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowBundlePriorityRangeRule:
    min: int
    max: int

    def check(self, item: ShadowBundle) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class ShadowBundleCodeLengthRule:
    max_length: int

    def check(self, item: ShadowBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowBundleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ShadowBundle) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ShadowBundleRequiredCodeRule:
    message: str

    def check(self, item: ShadowBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowBundleRequiredOwnerIdRule:
    message: str

    def check(self, item: ShadowBundle) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowBundleValidator:
    """Runs every rule of a shadow bundle."""

    rules: list[ShadowBundleRule]

    def validate(self, item: ShadowBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_bundle_validator() -> ShadowBundleValidator:
    return ShadowBundleValidator(
        rules=[ShadowBundleCodePrefixRule(prefix="OPS"), ShadowBundlePriorityRangeRule(min=32, max=3600), ShadowBundleCodeLengthRule(max_length=80), ShadowBundleNullRatioRangeRule(min=9.7, max=4210.5), ShadowBundleRequiredCodeRule(message="shadow bundle needs this field"), ShadowBundleRequiredOwnerIdRule(message="shadow bundle needs an entry")],
    )


class ShadowBundleStore(Protocol):
    """Keeps shadow bundles by code."""

    def find(self, code: str) -> ShadowBundle | None: ...

    def save(self, item: ShadowBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowBundle]: ...


@dataclass
class MemoryShadowBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowBundle]
    order: list[str]

    def find(self, code: str) -> ShadowBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowBundle) -> None:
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

    def list(self) -> list[ShadowBundle]:
        out: list[ShadowBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_bundle_store() -> ShadowBundleStore:
    return MemoryShadowBundleStore(items={}, order=[])


@dataclass
class CachedShadowBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowBundleStore
    entries: dict[str, ShadowBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowBundle]:
        return self.inner.list()


def new_cached_shadow_bundle_store(inner: MemoryShadowBundleStore, ttl: int, clock: Clock) -> ShadowBundleStore:
    return CachedShadowBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowBundleQuery:
    """Selects shadow bundles. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowBundle]) -> list[ShadowBundle]:
        matched: list[ShadowBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_bundles(store: ShadowBundleStore, query: ShadowBundleQuery) -> list[ShadowBundle]:
    return query.apply(store.list())


class ShadowBundleModifier(Protocol):
    """One step of the shadow bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowBundle, value: float) -> float: ...


@dataclass
class TitleShadowBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ShadowBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumShadowBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingShadowBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ShadowBundleCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: ShadowBundle, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class PercentShadowBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowBundleEngine:
    """Runs the shadow bundle steps in order and keeps a trace of each."""

    steps: list[ShadowBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ShadowBundle) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_shadow_bundle_engine() -> ShadowBundleEngine:
    return ShadowBundleEngine(
        steps=[TitleShadowBundleAdjuster(factors={"central": 1.07, "south": 1.04}), MinimumShadowBundleAdjuster(minimum=29.9), RoundingShadowBundleAdjuster(step=0.1), ShadowBundleCeilingOffsetAdjuster(weight=0.96), PercentShadowBundleAdjuster(percent=21.3)],
        trace=[],
        floor=3.7,
        ceiling=18819.6,
    )


@dataclass
class ShadowBundleView:
    """How screens and exports show a shadow bundle."""

    code_text: str
    title: str
    quantity_text: str
    priority: str
    owner_id_text: str
    version_text: str
    job_id_text: str
    null_ratio: str
    visible: str
    ceiling_text: str
    status_label: str


def to_shadow_bundle_view(item: ShadowBundle) -> ShadowBundleView:
    return ShadowBundleView(
        code_text=truncate(item.code, 40),
        title=item.title,
        quantity_text=str(item.quantity),
        priority=str(item.priority),
        owner_id_text=truncate(item.owner_id, 80),
        version_text=str(item.version),
        job_id_text=truncate(item.job_id, 64),
        null_ratio=format(item.null_ratio, ".2f"),
        visible=f"{item.visible}",
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_bundle_views(items: list[ShadowBundle]) -> list[ShadowBundleView]:
    views: list[ShadowBundleView] = []
    for item in items:
        views.append(to_shadow_bundle_view(item))
    return views


def sum_shadow_bundle_view(view: ShadowBundleView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_priority = int(view.priority)
    parsed_version = int(view.version_text)
    return float(parsed_quantity) + float(parsed_priority) + float(parsed_version)


@dataclass
class ShadowBundleWorkflow:
    """Moves shadow bundles through their life cycle and keeps a journal of what it did."""

    store: ShadowBundleStore
    validator: ShadowBundleValidator
    clock: Clock
    journal: list[str]
    engine: ShadowBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowBundleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowBundleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow bundle {code} not found")
        result = self.engine.compute(item)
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


def new_shadow_bundle_workflow(store: ShadowBundleStore, clock: Clock) -> ShadowBundleWorkflow:
    return ShadowBundleWorkflow(
        store=store,
        validator=default_shadow_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_bundle_engine(),
    )


def shadow_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_shadow_bundle_code(code: str) -> str:
    """Puts a shadow bundle code in its canonical SB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SB-"):
        return clean
    return f"SB-{clean.replace(' ', '-')}"
