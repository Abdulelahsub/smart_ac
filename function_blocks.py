"""Core signal types and function-block data structures."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

class DataType(Enum):
    BOOL = "BOOL"
    REAL = "REAL"
    TEXT = "TEXT"


@dataclass
class Signal:
    name: str
    data_type: DataType
    value: Any
    unit: str = ""
    # Stable unique tag address used by the editor and saved project.
    address: int = 0


@dataclass
class TimerState:
    preset_s: float
    elapsed_s: float = 0.0
    q: bool = False

    def update(self, inp: bool, dt_s: float) -> bool:
        if inp:
            self.elapsed_s = min(self.elapsed_s + dt_s, self.preset_s)
            self.q = self.elapsed_s >= self.preset_s
        else:
            self.elapsed_s = 0.0
            self.q = False
        return self.q


@dataclass
class LatchState:
    q: bool = False

    def update(self, s: bool, r: bool) -> bool:
        if r:
            self.q = False
        if s:
            self.q = True
        return self.q


class BlockKind(Enum):
    INPUT = "INPUT"
    OUTPUT = "OUTPUT"
    AND = "AND"
    OR = "OR"
    NOT = "NOT"
    GT = "GT"
    LT = "LT"
    ADD = "ADD"
    SUB = "SUB"
    MUL = "MUL"
    DIV = "DIV"
    MOVE = "MOVE"
    PT_LOOKUP = "PT_LOOKUP"
    TON = "TON"
    SR = "SR"
    SELECT = "SELECT"
    FORMULA = "FORMULA"
    FLAG = "FLAG"


TAG_BLOCK_WIDTH = 185
TAG_BLOCK_HEIGHT = 60


@dataclass
class FBDBlock:
    block_id: str
    kind: BlockKind
    title: str
    x: int
    y: int
    w: int = 130
    h: int = 62
    # `inputs` is the fixed semantic/calculation order.
    # `display_inputs` controls only the visual top-to-bottom terminal order.
    inputs: list[str] = field(default_factory=list)
    display_inputs: list[str] = field(default_factory=list)
    output: Optional[str] = None
    parameter: Any = None
    editable: bool = False
    user_created: bool = False
    protected: bool = False
    timer: Optional[TimerState] = None
    latch: Optional[LatchState] = None

    canvas_items: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.x = int(self.x)
        self.y = int(self.y)
        self.w = max(70, int(self.w))
        self.h = max(40, int(self.h))
        self.inputs = [str(name).strip() for name in self.inputs if str(name).strip()]
        if not self.display_inputs:
            self.display_inputs = list(self.inputs)
        if self.kind in {BlockKind.INPUT, BlockKind.OUTPUT, BlockKind.FLAG}:
            self.w = TAG_BLOCK_WIDTH
            self.h = TAG_BLOCK_HEIGHT


@dataclass
class Wire:
    source_signal: str
    points: list[tuple[int, int]]
    canvas_item: Optional[int] = None
