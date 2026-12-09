"""Where the tiles of a board sit (#264) — pure geometry, no tmux.

A board is a tmux window on ccc's server (see board_tmux). Its panes are
placed with one custom layout (`select-layout <layout>`), computed here:

    ┌──────┬──────────────────────────┐
    │      │ tabs (TABS_ROWS)         │
    │ ccc  ├────────────┬─────────────┤
    │ (its │  tile 1    │  tile 2     │   ← the tiles: a preset, or the
    │ menu)│            ├─────────────┤     shape the user dragged / resized
    │      │            │  tile 3     │     them into (kept per board)
    │      ├────────────┴─────────────┤
    │      │ prompt bar (1 row)       │
    ├──────┴──────────────────────────┤
    │ ccc's key strip (1 row)         │
    └─────────────────────────────────┘

ccc's own pane (and its key strip) are in a board's window only while the
board is shown; a board in the background holds just its tabs, tiles and bar.

Two kinds of tree:
- a *shape*: the tiles' arrangement without sizes — splits ("h": side by
  side, "v": one under another) whose children have a weight ("s"), and
  leaves naming a tile ({"tile": id}). JSON, stored with the board.
- a *cell*: a tmux layout cell with absolute sizes and pane ids, what
  `select-layout` takes (dump()) and `#{window_layout}` gives (parse()).
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

# The presets (Edit board → Layout, keys 1–5 on the board).
ONE, TWO, THREE, GRID, BIG = 1, 2, 3, 4, 5
PRESETS = (ONE, TWO, THREE, GRID, BIG)
DEFAULT_PRESET = TWO
# Most tiles on a board: the keys 1–9 jump to them.
MAX_TILES = 9
# Under this a tile is cramped for Claude Code (Edit board warns, doesn't refuse).
MIN_TILE_COLUMNS = 80
MIN_TILE_ROWS = 20

# ccc's column while it's shown on the board (cli_pane.SIDEBAR_COLUMNS).
SIDEBAR_COLUMNS = 32
# The tab row's pane: tmux draws pane titles at the top (pane-border-status
# top), and the topmost panes give a row to it — so 2 rows: that frame line
# and the tabs.
TABS_ROWS = 2
BAR_ROWS = 1
STRIP_ROWS = 1


# --- shapes -----------------------------------------------------------------

def leaf(tile: int, weight: float = 1.0) -> dict:
    return {"tile": tile, "s": weight}


def split(kind: str, children: list[dict], weight: float = 1.0) -> dict:
    return {"t": kind, "s": weight, "c": children}


def _grid(tiles: list[int], columns: int) -> dict:
    """Rows of `columns` tiles; a short last row's tiles are wider."""
    rows = [tiles[i:i + columns] for i in range(0, len(tiles), columns)]
    built = [split("h", [leaf(t) for t in row]) if len(row) > 1 else leaf(row[0]) for row in rows]
    return built[0] if len(built) == 1 else split("v", built)


def preset_shape(preset: int, tiles: list[int]) -> dict | None:
    """The tiles (in order) arranged by a preset; None without tiles.

    1 One: one under another (one tile = the whole board).
    2 / 3 side by side: 2 / 3 columns; more tiles go on into new rows.
    4 2 × 2: a grid as square as it gets (2 × 2, 3 × 3).
    5 Big + 2: the first one on the left half, the others stacked right."""
    if not tiles:
        return None
    if len(tiles) == 1:
        return leaf(tiles[0])
    if preset == ONE:
        return split("v", [leaf(t) for t in tiles])
    if preset == THREE:
        return _grid(tiles, 3)
    if preset == GRID:
        return _grid(tiles, math.ceil(math.sqrt(len(tiles))))
    if preset == BIG:
        rest = tiles[1:]
        right = leaf(rest[0]) if len(rest) == 1 else split("v", [leaf(t) for t in rest])
        return split("h", [leaf(tiles[0]), right])
    return _grid(tiles, 2)


def shape_tiles(shape: dict | None) -> list[int]:
    """The tiles of a shape in reading order (left to right, top to bottom
    within each split) — the board's tile numbers."""
    if shape is None:
        return []
    if "tile" in shape:
        return [shape["tile"]]
    return [t for child in shape["c"] for t in shape_tiles(child)]


def load_shape(text: str | None) -> dict | None:
    """A stored shape; None when there's none or it's broken."""
    if not text:
        return None
    try:
        shape = json.loads(text)
    except ValueError:
        return None
    return shape if _valid_shape(shape) else None


def _valid_shape(shape) -> bool:
    if not isinstance(shape, dict):
        return False
    if "tile" in shape:
        return isinstance(shape["tile"], int)
    children = shape.get("c")
    return shape.get("t") in ("h", "v") and isinstance(children, list) and len(children) >= 2 and \
        all(_valid_shape(c) for c in children)


def dump_shape(shape: dict | None) -> str | None:
    return json.dumps(shape, separators=(",", ":")) if shape is not None else None


def remove_tile(shape: dict | None, tile: int) -> dict | None:
    """The shape without one tile; its neighbours take the room. A split left
    with one child becomes that child."""
    if shape is None:
        return None
    if "tile" in shape:
        return None if shape["tile"] == tile else shape
    children = [c for c in (remove_tile(child, tile) for child in shape["c"]) if c is not None]
    if not children:
        return None
    if len(children) == 1:
        return {**children[0], "s": shape.get("s", 1.0)}
    return {**shape, "c": children}


def insert_tile(shape: dict | None, beside: int, tile: int, kind: str) -> dict:
    """The shape with a new tile next to `beside`: right of it ("h") or under it ("v"), the two sharing its
    room (the tile menu's Split, #414). Inside a split of the same kind the new tile is one more child there;
    else `beside` becomes a split of the two. Not on the board: the new tile at the end."""
    if shape is None:
        return leaf(tile)

    def walk(node: dict) -> dict | None:
        if "tile" in node:
            if node["tile"] != beside:
                return None
            return split(kind, [leaf(beside, 1.0), leaf(tile, 1.0)], node.get("s", 1.0))
        for index, child in enumerate(node["c"]):
            if "tile" in child and child["tile"] == beside and node["t"] == kind:
                half = float(child.get("s", 1.0)) / 2
                children = [*node["c"][:index], {**child, "s": half}, leaf(tile, half), *node["c"][index + 1:]]
                return {**node, "c": children}
            changed = walk(child)
            if changed is not None:
                return {**node, "c": [*node["c"][:index], changed, *node["c"][index + 1:]]}
        return None

    found = walk(shape)
    if found is not None:
        return found
    return split(kind, [shape, leaf(tile)]) if "tile" in shape else {**shape, "c": [*shape["c"], leaf(tile)]}


# --- cells ------------------------------------------------------------------

@dataclass
class Cell:
    """A tmux layout cell: a pane ("p", with its id as a number: %12 → 12)
    or a split ("h": children side by side, "v": one under another)."""

    kind: str
    width: int
    height: int
    x: int = 0
    y: int = 0
    pane: int | None = None
    children: list["Cell"] = field(default_factory=list)

    def panes(self) -> list[int]:
        if self.kind == "p":
            return [self.pane] if self.pane is not None else []
        return [p for child in self.children for p in child.panes()]

    def find(self, pane: int) -> "Cell | None":
        if self.kind == "p":
            return self if self.pane == pane else None
        for child in self.children:
            found = child.find(pane)
            if found is not None:
                return found
        return None


def _sizes(total: int, weights: list[float]) -> list[int]:
    """`total` cells (the borders between children already taken off)
    shared by weight, each at least 1; the rounding goes to the last ones."""
    count = len(weights)
    if total < count:
        return [1] * count
    weights = [w if w > 0 else 1.0 for w in weights]
    whole = sum(weights)
    sizes = [max(1, int(total * w / whole)) for w in weights]
    extra = total - sum(sizes)
    index = count - 1
    while extra != 0:
        if extra > 0:
            sizes[index] += 1
            extra -= 1
        elif sizes[index] > 1:
            sizes[index] -= 1
            extra += 1
        index = (index - 1) % count
    return sizes


def fit(shape: dict, width: int, height: int, panes: dict[int, int], x: int = 0, y: int = 0) -> Cell:
    """The shape laid out in `width` × `height` at (x, y), each tile on its
    pane (`panes`: tile → pane number). One cell of border between
    neighbours, as tmux draws them."""
    if "tile" in shape:
        return Cell("p", width, height, x, y, pane=panes[shape["tile"]])
    kind, children = shape["t"], shape["c"]
    borders = len(children) - 1
    room = (width if kind == "h" else height) - borders
    sizes = _sizes(room, [float(c.get("s", 1.0)) for c in children])
    cells, offset = [], x if kind == "h" else y
    for child, size in zip(children, sizes):
        if kind == "h":
            cells.append(fit(child, size, height, panes, offset, y))
        else:
            cells.append(fit(child, width, size, panes, x, offset))
        offset += size + 1
    return Cell(kind, width, height, x, y, children=cells)


def window(width: int, height: int, shape: dict | None, panes: dict[int, int], tabs: int, bar: int,
           ccc: int | None = None, strip: int | None = None, strip_rows: int = STRIP_ROWS) -> Cell:
    """The board window's whole layout: the tabs, the tiles (`shape`, each
    tile on its pane: `panes`) and the bar in a column — with ccc's pane on
    its left and the strip under everything when `ccc` / `strip` are given
    (`strip_rows` high: the strip grows when its keys wrap)."""
    strip_rows = max(1, min(strip_rows, height // 4))
    top_height = height - (strip_rows + 1 if strip is not None else 0)
    column_x = SIDEBAR_COLUMNS + 1 if ccc is not None else 0
    column_width = width - column_x
    area_height = top_height - TABS_ROWS - BAR_ROWS - 2
    parts = [Cell("p", column_width, TABS_ROWS, column_x, 0, pane=tabs)]
    if shape is not None:
        parts.append(fit(shape, column_width, area_height, panes, column_x, TABS_ROWS + 1))
        bar_y = TABS_ROWS + 1 + area_height + 1
    else:  # no tile yet: the tabs take the room
        parts[0].height = top_height - BAR_ROWS - 1
        bar_y = parts[0].height + 1
    parts.append(Cell("p", column_width, BAR_ROWS, column_x, bar_y, pane=bar))
    top = Cell("v", column_width, top_height, column_x, 0, children=parts)
    if ccc is not None:
        top = Cell("h", width, top_height, 0, 0, children=[
            Cell("p", SIDEBAR_COLUMNS, top_height, 0, 0, pane=ccc), top])
    if strip is None:
        return top
    return Cell("v", width, height, 0, 0, children=[
        top, Cell("p", width, strip_rows, 0, top_height + 1, pane=strip)])


def tile_area(width: int, height: int, with_ccc: bool = True) -> tuple[int, int]:
    """Columns × rows the tiles share in a window of `width` × `height`."""
    column_width = width - (SIDEBAR_COLUMNS + 1 if with_ccc else 0)
    top_height = height - (STRIP_ROWS + 1 if with_ccc else 0)
    return column_width, top_height - TABS_ROWS - BAR_ROWS - 2


def smallest_tile(shape: dict | None, width: int, height: int) -> tuple[int, int] | None:
    """The narrowest columns and fewest rows a tile gets (with its title
    row taken off) — for Edit board's warning; None without tiles."""
    if shape is None:
        return None
    tiles = shape_tiles(shape)
    cell = fit(shape, width, height, {t: t for t in tiles})
    leaves = [cell.find(t) for t in tiles]
    return min(c.width for c in leaves), min(c.height for c in leaves) - 1


def shape_of(cell: Cell, tile_of: dict[int, int] | None = None) -> dict:
    """A cell tree back to a shape: weights = the sizes tmux gave them, the
    leaves named by tile (`tile_of`: pane → tile; the pane itself without)."""
    if cell.kind == "p":
        return leaf(tile_of[cell.pane] if tile_of is not None else cell.pane)
    children = []
    for child in cell.children:
        shaped = shape_of(child, tile_of)
        shaped["s"] = child.width if cell.kind == "h" else child.height
        children.append(shaped)
    return split(cell.kind, children)


def tile_cells(root: Cell, tile_panes: set[int]) -> Cell | None:
    """The part of a window's layout holding exactly the tiles (`tile_panes`):
    the smallest cell with all of them — None when the tiles aren't one block
    (or there are none)."""
    if not tile_panes:
        return None
    if set(root.panes()) == tile_panes:
        return root
    if root.kind == "p":
        return None
    for child in root.children:
        if tile_panes <= set(child.panes()):
            return tile_cells(child, tile_panes)
    # Several children of this split together: the tiles' run of them.
    run = [c for c in root.children if set(c.panes()) & tile_panes]
    if not run or set(p for c in run for p in c.panes()) != tile_panes:
        return None
    first, last = run[0], run[-1]
    if root.kind == "h":
        width = last.x + last.width - first.x
        return Cell("h", width, root.height, first.x, root.y, children=run)
    height = last.y + last.height - first.y
    return Cell("v", root.width, height, root.x, first.y, children=run)


# --- tmux's text ------------------------------------------------------------

def checksum(body: str) -> str:
    """tmux's layout checksum (layout_checksum in tmux's layout-custom.c)."""
    value = 0
    for char in body:
        value = (value >> 1) + ((value & 1) << 15)
        value = (value + ord(char)) & 0xFFFF
    return f"{value:04x}"


def _body(cell: Cell) -> str:
    head = f"{cell.width}x{cell.height},{cell.x},{cell.y}"
    if cell.kind == "p":
        return f"{head},{cell.pane}"
    inner = ",".join(_body(c) for c in cell.children)
    return f"{head}{{{inner}}}" if cell.kind == "h" else f"{head}[{inner}]"


def dump(cell: Cell) -> str:
    """The layout as `select-layout` takes it (the classic text form, which
    every tmux since 1.x reads)."""
    body = _body(cell)
    return f"{checksum(body)},{body}"


def parse(text: str) -> Cell:
    """`#{window_layout}`: the classic text (`b25d,80x24,0,0{…}`) or, from
    tmux 3.6 on, JSON ({"V": 2, "L": {...}}). ValueError if it's neither."""
    text = text.strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError as error:
            raise ValueError(f"not a tmux layout: {text[:40]!r}") from error
        return _from_json(data.get("L", data))
    comma = text.find(",")
    if comma != 4:
        raise ValueError(f"not a tmux layout: {text[:40]!r}")
    cell, rest = _parse_cell(text[comma + 1:])
    if rest:
        raise ValueError(f"not a tmux layout: {text[:40]!r}")
    return cell


def _from_json(node: dict) -> Cell:
    kind = node.get("t")
    width, height, x, y = (int(node.get(k, 0)) for k in ("w", "h", "x", "y"))
    if kind == "p":
        pane = node.get("I")
        number = int(str(pane).lstrip("%")) if pane is not None else int(node.get("i", 0))
        return Cell("p", width, height, x, y, pane=number)
    if kind in ("h", "v"):
        return Cell(kind, width, height, x, y, children=[_from_json(c) for c in node.get("c", [])])
    raise ValueError(f"unknown layout cell {kind!r}")


def _number(text: str) -> tuple[int, str]:
    end = 0
    while end < len(text) and text[end].isdigit():
        end += 1
    if end == 0:
        raise ValueError(f"not a tmux layout near {text[:20]!r}")
    return int(text[:end]), text[end:]


def _parse_cell(text: str) -> tuple[Cell, str]:
    width, text = _number(text)
    if not text.startswith("x"):
        raise ValueError("not a tmux layout")
    height, text = _number(text[1:])
    if not text.startswith(","):
        raise ValueError("not a tmux layout")
    x, text = _number(text[1:])
    if not text.startswith(","):
        raise ValueError("not a tmux layout")
    y, text = _number(text[1:])
    if text.startswith(","):
        # A pane id — or the next sibling's size ("…,80x24…"): a pane id has no "x" after it.
        pane, rest = _number(text[1:])
        if not rest.startswith("x"):
            return Cell("p", width, height, x, y, pane=pane), rest
    if text[:1] in ("{", "["):
        kind, close = ("h", "}") if text[0] == "{" else ("v", "]")
        children, text = [], text[1:]
        while True:
            child, text = _parse_cell(text)
            children.append(child)
            if text.startswith(","):
                text = text[1:]
                continue
            if text.startswith(close):
                return Cell(kind, width, height, x, y, children=children), text[1:]
            raise ValueError("not a tmux layout")
    raise ValueError("not a tmux layout")
