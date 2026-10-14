"""Manual join path templates: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualJoinPathTemplateStatus(StrEnum):
    """Where a manual join path template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualJoinPathTemplate:
    """A manual join path template as the join path team keeps it."""

    code: str
    name: str
    margin: float
    schema_version: int
    budget: float
    visible: bool
    revision: int
    category: str
    updated_at: int
    grace_days: int
    status: ManualJoinPathTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualJoinPathTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualJoinPathTemplateStatus) -> bool:
        match self.status:
            case ManualJoinPathTemplateStatus.REQUESTED:
                match next_:
                    case ManualJoinPathTemplateStatus.EXPIRED:
                        return True
                return False
            case ManualJoinPathTemplateStatus.GRANTED:
                match next_:
                    case ManualJoinPathTemplateStatus.EXPIRED:
                        return True
                return False
            case ManualJoinPathTemplateStatus.REVOKED:
                return next_ == ManualJoinPathTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: ManualJoinPathTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual join path template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_value(self) -> float:
        return round(self.budget + float(self.revision), 2)

    def copy(self) -> ManualJoinPathTemplate:
        return ManualJoinPathTemplate(
            code=self.code,
            name=self.name,
            margin=self.margin,
            schema_version=self.schema_version,
            budget=self.budget,
            visible=self.visible,
            revision=self.revision,
            category=self.category,
            updated_at=self.updated_at,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_join_path_template(code: str, name: str) -> ManualJoinPathTemplate:
    """Starts a manual join path template in status requested."""
    return ManualJoinPathTemplate(
        code=code,
        name=name,
        margin=0.0,
        schema_version=0,
        budget=0.0,
        visible=False,
        revision=0,
        category="",
        updated_at=0,
        grace_days=0,
        status=ManualJoinPathTemplateStatus.REQUESTED,
    )


class ManualJoinPathTemplateRule(Protocol):
    """A rule a manual join path template must pass. Check returns its problems, or none."""

    def check(self, item: ManualJoinPathTemplate) -> list[str]: ...


@dataclass
class ManualJoinPathTemplateNameLengthRule:
    max_length: int

    def check(self, item: ManualJoinPathTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualJoinPathTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ManualJoinPathTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualJoinPathTemplateRequiredNameRule:
    message: str

    def check(self, item: ManualJoinPathTemplate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualJoinPathTemplateMarginRangeRule:
    min: float
    max: float

    def check(self, item: ManualJoinPathTemplate) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class ManualJoinPathTemplateRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ManualJoinPathTemplate) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualJoinPathTemplateBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ManualJoinPathTemplate) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class ManualJoinPathTemplateValidator:
    """Runs every rule of a manual join path template."""

    rules: list[ManualJoinPathTemplateRule]

    def validate(self, item: ManualJoinPathTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualJoinPathTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualJoinPathTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_join_path_template_validator() -> ManualJoinPathTemplateValidator:
    return ManualJoinPathTemplateValidator(
        rules=[ManualJoinPathTemplateNameLengthRule(max_length=1000), ManualJoinPathTemplateCodePrefixRule(prefix="REF"), ManualJoinPathTemplateRequiredNameRule(message="manual join path template needs this field"), ManualJoinPathTemplateMarginRangeRule(min=1.0, max=4703.3), ManualJoinPathTemplateRevisionRangeRule(min=120, max=120), ManualJoinPathTemplateBudgetRangeRule(min=3.9, max=581.2)],
    )


class ManualJoinPathTemplateStore(Protocol):
    """Keeps manual join path templates by code."""

    def find(self, code: str) -> ManualJoinPathTemplate | None: ...

    def save(self, item: ManualJoinPathTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualJoinPathTemplate]: ...


@dataclass
class MemoryManualJoinPathTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualJoinPathTemplate]
    order: list[str]

    def find(self, code: str) -> ManualJoinPathTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualJoinPathTemplate) -> None:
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

    def list(self) -> list[ManualJoinPathTemplate]:
        out: list[ManualJoinPathTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_join_path_template_store() -> ManualJoinPathTemplateStore:
    return MemoryManualJoinPathTemplateStore(items={}, order=[])


@dataclass
class CachedManualJoinPathTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualJoinPathTemplateStore
    entries: dict[str, ManualJoinPathTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualJoinPathTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualJoinPathTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualJoinPathTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualJoinPathTemplate]:
        return self.inner.list()


def new_cached_manual_join_path_template_store(
    inner: MemoryManualJoinPathTemplateStore,
    ttl: int,
    clock: Clock,
) -> ManualJoinPathTemplateStore:
    return CachedManualJoinPathTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualJoinPathTemplateQuery:
    """Selects manual join path templates. Empty fields match all."""

    category: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualJoinPathTemplate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualJoinPathTemplate]) -> list[ManualJoinPathTemplate]:
        matched: list[ManualJoinPathTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_join_path_templates(
    store: ManualJoinPathTemplateStore,
    query: ManualJoinPathTemplateQuery,
) -> list[ManualJoinPathTemplate]:
    return query.apply(store.list())


class ManualJoinPathTemplateModifier(Protocol):
    """One step of the manual join path template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualJoinPathTemplate, value: float) -> float: ...


@dataclass
class MinimumManualJoinPathTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualJoinPathTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryManualJoinPathTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ManualJoinPathTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualJoinPathTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualJoinPathTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapManualJoinPathTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualJoinPathTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualJoinPathTemplateEngine:
    """Runs the manual join path template steps in order and keeps a trace of each."""

    steps: list[ManualJoinPathTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualJoinPathTemplate) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualJoinPathTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_join_path_template_engine() -> ManualJoinPathTemplateEngine:
    return ManualJoinPathTemplateEngine(
        steps=[MinimumManualJoinPathTemplateAdjuster(minimum=3.1), CategoryManualJoinPathTemplateAdjuster(factors={"north": 1.14}), RoundingManualJoinPathTemplateAdjuster(step=0.25), CapManualJoinPathTemplateAdjuster(cap=6768.0)],
        trace=[],
        floor=2.3,
        ceiling=8099.1,
    )


def probe_manual_join_path_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-join-path-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_join_path_template_code(code: str) -> str:
    """Puts a manual join path template code in its canonical MJPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MJPT-"):
        return clean
    return f"MJPT-{clean.replace(' ', '-')}"
