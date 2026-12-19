"""Optional FreeCAD 1.1 Python check of locally supplied STEP solids. No network."""

import sys
from pathlib import Path
import FreeCAD, Part

path = Path(sys.argv[1])
if not __debug__:
    raise SystemExit("Assertions required")


def position(k, mat):
    s = Part.read(str(path / (k + ".stp")))
    m = FreeCAD.Matrix(*[float(x) for x in mat + [0, 0, 0, 1]])
    s.transformShape(m)
    return s


for j, p in [
    (
        position("j1", [0, 1, 0, -2.1, 1, 0, 0, -21.72, 0, 0, -1, -1.4]),
        position("p1", [0, 0, 1, 9.9, 0, 1, 0, 2.82, -1, 0, 0, 3.8]),
    ),
    (
        position("j2", [1, 0, 0, 5.05814, 0, -1, 0, 4.8, 0, 0, 1, 12]),
        position("p2", [0, 1, 0, 0.28, -1, 0, 0, 0, 0, 0, 1, 12]),
    ),
]:
    assert j.isValid() and p.isValid()
    print("Socket:", j.BoundBox, "plug:", p.BoundBox)
    overlaps = j.common(p).Solids
    print(
        "Rigid overlap regions (contacts/latches included):",
        [(round(s.Volume, 3), str(s.BoundBox)) for s in overlaps],
    )
    assert len(overlaps) in [3, 5]
