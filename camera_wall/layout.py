"""Where the pictures are on the display."""

from dataclasses import dataclass
import math

GAP = 6
STEPS = 16, 12, 9, 6, 4, 2, 1       # cameras on one page, from the most to the fewest


@dataclass(frozen=True)
class Box:
    """Middle and size."""
    x: float
    y: float
    w: float
    h: float

    def has(self, x, y):
        return abs(x - self.x) <= self.w / 2 and abs(y - self.y) <= self.h / 2

    def towards(self, other, t):
        return Box(*(a + (b - a) * t for a, b in zip((self.x, self.y, self.w, self.h), (other.x, other.y, other.w, other.h), strict=True)))


def _cell(column, row, wide, tall, w, h):
    """A box over some cells of a grid. Neighbors share the gap between them."""
    return Box((column + wide / 2) * w, (row + tall / 2) * h, wide * w - GAP, tall * h - GAP)


def even(count, width, height):
    """All of the same size, as large as possible, with the last row in the middle."""
    best = None
    for columns in range(1, count + 1):
        rows = math.ceil(count / columns)
        side = min(width / columns, height / rows * 16 / 9)
        if best is None or side > best[0] + 0.01:
            best = side, columns, rows
    side, columns, rows = best
    # Pictures use all of the height that is there. Those of doorbells are taller than wide.
    w, h = side, min(height / rows, side * 9 / 16)
    boxes = []
    for row in range(rows):
        here = min(columns, count - row * columns)
        for column in range(here):
            boxes.append(Box(width / 2 + (column - (here - 1) / 2) * w, height / 2 + (row - (rows - 1) / 2) * h, w - GAP, h - GAP))
    return boxes


def large(count, width, height):
    """The first one large, and the others around it."""
    if count < 3:
        return even(count, width, height)
    cells, big = next(((cells, big) for cells, big in ((3, 2), (4, 3), (4, 2)) if cells * cells - big * big >= count - 1), (5, 3))
    w, h = width / cells, height / cells
    boxes = [_cell(0, 0, big, big, w, h)]
    right = [(big + column, row) for row in range(big) for column in range(cells - big)]
    below = [(column, big + row) for row in range(cells - big) for column in range(cells)]
    boxes += [_cell(column, row, 1, 1, w, h) for column, row in (right + below)[:count - 1]]
    # Rows that stay empty leave the same space above and below.
    spare = height - max(box.y + (box.h + GAP) / 2 for box in boxes)
    return [Box(box.x, box.y + spare / 2, box.w, box.h) for box in boxes]


def places(count, kind, width, height):
    if count < 1:
        return []
    return (large if kind == "large" else even)(count, width, height)


def pages(things, most):
    """Cut a list into pages. The last one is as full as the others, by starting earlier."""
    if len(things) <= most:
        return [things]
    cut = [things[at:at + most] for at in range(0, len(things), most)]
    cut[-1] = things[-most:]
    return cut


def fit_in(box, width, height):
    """The largest box with the shape of a picture in the middle of another one."""
    if width <= 0 or height <= 0:
        return box
    scale = min(box.w / width, box.h / height)
    return Box(box.x, box.y, width * scale, height * scale)


def neighbor(boxes, at, way):
    """The box to the left, right, up or down of the one with the number ``at``. None at the edge."""
    here = boxes[at]
    across = way in ("left", "right")
    sign = 1 if way in ("right", "down") else -1
    best = None
    for number, box in enumerate(boxes):
        along, aside = ((box.x - here.x, box.y - here.y) if across else (box.y - here.y, box.x - here.x))
        if number != at and along * sign > 1 and (not across or abs(aside) < (box.h + here.h) / 2 - 1):
            cost = abs(along) + 2 * abs(aside)
            if best is None or cost < best[0]:
                best = cost, number
    return best and best[1]
