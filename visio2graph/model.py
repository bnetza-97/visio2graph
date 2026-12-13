"""Raw (lossless) layer: what the Visio file says, in absolute page coordinates."""
from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class Shape:
    sid: str                      # Visio shape ID (unique per page)
    parent: Optional[str]         # parent shape ID (group) or None
    kind: str = "Shape"           # Shape | Group | Foreign
    master: str = ""              # master (stencil) name, '' if drawn by hand
    name: str = ""
    text: str = ""                # own text only
    bbox: tuple = (0, 0, 0, 0)    # x0, y0, x1, y1 in page inches, y up
    angle: float = 0.0
    is_1d: bool = False
    begin: Optional[tuple] = None
    end: Optional[tuple] = None
    path: list = field(default_factory=list)   # polyline in page coords
    open_path: bool = False       # 2-D shape made only of unfilled lines
    props: dict = field(default_factory=dict)  # Shape Data
    user: dict = field(default_factory=dict)   # User-defined cells
    fill: str = ""
    line_color: str = ""
    line_pattern: int = 1
    line_weight: float = 0.0
    begin_arrow: int = 0
    end_arrow: int = 0
    no_fill: bool = False
    no_line: bool = False
    layers: list = field(default_factory=list)
    links: list = field(default_factory=list)
    image: str = ""               # hash of embedded picture / metafile
    structure: str = ""           # container | list | callout
    rel_members: list = field(default_factory=list)
    z: int = 0
    children: list = field(default_factory=list)
    text_color: str = ""          # colour of the first text run
    line_colors: list = field(default_factory=list)   # one colour per text line ('' = default/black)
    text_size: float = 0.0        # points
    geom: str = ""                # ellipse | rect | '' (other)
    hidden: bool = False          # all of its layers are switched to invisible
    rel_target: str = ""          # a Visio callout: the shape it is attached to
    tips: list = field(default_factory=list)   # ends of unfilled lines drawn out of a 2-D shape (arms of an Ethernet bar)
    axis: list = field(default_factory=list)   # long axis of an elongated 2-D shape (e.g. a block arrow), page coords

    @property
    def width(self):
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self):
        return self.bbox[3] - self.bbox[1]

    @property
    def center(self):
        return ((self.bbox[0] + self.bbox[2]) / 2, (self.bbox[1] + self.bbox[3]) / 2)

    def to_dict(self):
        return asdict(self)


@dataclass
class Connect:
    from_sid: str
    from_cell: str
    to_sid: str
    to_cell: str


@dataclass
class Page:
    index: int
    name: str
    width: float
    height: float
    background: bool = False
    back_page: str = ""
    shapes: dict = field(default_factory=dict)   # sid -> Shape
    roots: list = field(default_factory=list)    # top-level sids in z order
    connects: list = field(default_factory=list)
    layers: list = field(default_factory=list)
    title: str = ""               # heading written above the drawing
    hidden_layers: list = field(default_factory=list)   # names of layers that are switched to invisible


@dataclass
class Document:
    path: str
    name: str
    fmt: str
    pages: list = field(default_factory=list)
    masters: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
