"""Convert CIM marker coordinates to portable SVG paths."""

from math import hypot, isfinite


def _xy(value):
    x, y = float(value[0]), -float(value[1])
    if not isfinite(x) or not isfinite(y):
        raise ValueError("Non-finite marker coordinate")
    return x, y


def _coords(point):
    return " ".join(f"{value or 0:.15g}" for value in point)


def _arc(start, arc):
    end, center = map(_xy, arc[:2])
    minor, clockwise = arc[2:]
    if minor not in (0, 1) or clockwise not in (0, 1):
        raise ValueError("Invalid circular arc flags")
    radius = hypot(start[0] - center[0], start[1] - center[1])
    if not radius or not isfinite(radius):
        raise ValueError("Invalid circular arc radius")
    prefix = f"A {radius:.15g} {radius:.15g} 0"
    if end == start:
        opposite = (2 * center[0] - start[0], 2 * center[1] - start[1])
        commands = [
            f"{prefix} 0 {clockwise} {_coords(opposite)}",
            f"{prefix} 0 {clockwise} {_coords(end)}",
        ]
        return (
            commands,
            end,
            [
                (center[0] - radius, center[1] - radius),
                (center[0] + radius, center[1] + radius),
            ],
        )
    return (
        [f"{prefix} {1 - minor} {clockwise} {_coords(end)}"],
        end,
        [
            (center[0] - radius, center[1] - radius),
            (center[0] + radius, center[1] + radius),
        ],
    )


def marker_path(geometry):
    keys = tuple(
        key for key in ("rings", "paths", "curveRings", "curvePaths") if key in geometry
    )
    if len(keys) != 1:
        raise ValueError("Expected rings or paths in vector marker geometry")
    (key,) = keys
    closed = key in {"rings", "curveRings"}
    points = []
    commands = []
    for part in geometry[key]:
        if len(part) < 2:
            raise ValueError("Marker path requires at least two vertices")
        start = _xy(part[0])
        points.append(start)
        commands.append("M " + _coords(start))
        for segment in part[1:]:
            if not isinstance(segment, dict):
                start = _xy(segment)
                commands.append("L " + _coords(start))
            elif len(segment.get("b", ())) == 3:
                start, first, second = map(_xy, segment["b"])
                commands.append("C " + " ".join(map(_coords, (first, second, start))))
                points.extend((first, second))
            elif len(segment.get("a", ())) == 4:
                arcs, start, bounds = _arc(start, segment["a"])
                commands.extend(arcs)
                points.extend(bounds)
            else:
                raise ValueError("Unsupported marker curve segment")
            points.append(start)
        if closed:
            commands.append("Z")
    if not points:
        raise ValueError("Empty vector marker geometry")
    return " ".join(commands), closed, points
