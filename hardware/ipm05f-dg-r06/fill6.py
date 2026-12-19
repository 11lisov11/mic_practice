"""Run only on a fresh output of cad6.py in a scratch directory with KiCad Python."""
from pathlib import Path
import pcbnew as k

path = Path(__file__).resolve().parent / "ISO06/ISO06.kicad_pcb"
board = k.LoadBoard(str(path))
if not board or board.GetCopperLayerCount() != 4 or len(board.Zones()) != 8:
    raise SystemExit("Unexpected board or layers")
if '(filled_polygon' in path.read_text(encoding='utf-8'):
    raise SystemExit("Already filled. Use a newly generated copy.")
k.ZONE_FILLER(board).Fill(board.Zones())
if not k.SaveBoard(str(path), board):
    raise SystemExit("Cannot save board")
