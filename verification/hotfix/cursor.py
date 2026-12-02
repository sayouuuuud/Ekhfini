"""Check local pointer shape changes cannot replace the frozen broadcast sprite."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "phase2"), str(root / "phase3")]
import integration as lab
from stream import monitor


def verify_rejoin(stream, baseline, final_position, label):
    reached = stream.frame(lab, lambda row: row[:2] == final_position)
    origin = baseline[0]
    samples = [row for row in stream.frames if origin < row[0] < final_position[0]]
    lab.verify(len({row[0] for row in samples}) >= 3,
               f"{label}: cursor reaches the live location through intermediate frames")
    x = [origin, *(row[0] for row in samples), final_position[0]]
    lab.verify(all(0 <= right - left <= 46 for left, right in zip(x, x[1:])),
               f"{label}: cursor moves gradually through {x}")
    lab.verify(all(row[5] == baseline[5] for row in samples),
               f"{label}: intermediate frames keep the frozen cursor shape")
    return reached


def pointer(x):
    lab.probe("Pointer", "(iis)", x, 190, "move")
    lab.wait_for(lambda: lab.probe("ReadPhase3")["pointer"] == [x, 190], f"local cursor at {x}")


def test():
    lab.wait_for(lab.alive, "daemon")
    lab.wait_for(lambda: lab.probe("ReadPhase3"), "lab probe")
    lab.probe("SetOverview", "(b)", False)
    lab.open_window("io.lab.Cursor", "Cursor test fixture")
    lab.wait_for(lambda: not lab.labsnapshot()["overview_visible"], "desktop visible")
    lab.probe("InstallCursorFixtures")
    modes = [(2, "monitor metadata", None), (1, "monitor embedded", None),
             (2, "area metadata", (0, 0, 1024, 768))]
    for mode, label, area in modes:
        pointer(110 if mode == 2 else 370)
        with monitor(lab, cursor_mode=mode, area=area) as stream:
            if mode == 2:
                baseline = stream.frame(lab, lambda row: row[:2] == (110, 190) and row[5] != 0)
                for _ in range(3):
                    baseline = stream.frame(lab, lambda row: row[:2] == (110, 190) and row[5] != 0)
            else:
                for _ in range(3):
                    no_cursor_pixels = stream.frame(lab)[2]
                pointer(110)
                baseline = stream.frame(lab, lambda row: row[2] != no_cursor_pixels)
                lab.verify(baseline[2] != no_cursor_pixels,
                           "embedded: public pointer is present in video pixels")
            for x in (180, 270):
                pointer(x)
                exported = stream.frame(lab)
                if mode == 2:
                    lab.verify(exported[:2] == baseline[:2] and exported[5] == baseline[5],
                               f"{label}: frozen position, hotspot and bitmap at local x={x}")
                else:
                    lab.verify(exported[2] == baseline[2],
                               f"{label}: frozen cursor pixels at local x={x}")
            stream.frames.clear()
            pointer(370)
            if mode == 2:
                verify_rejoin(stream, baseline, (370, 190), label)
                resumed = stream.frame(lab, lambda row: row[:2] == (370, 190) and row[5] not in (0, baseline[5]))
                print(f"PASS {label}: live cursor shape resumes on public content ({baseline[5]} -> {resumed[5]})")
            else:
                stream.frame(lab, lambda row: row[2] == no_cursor_pixels)
                transient = {row[2] for row in stream.frames} - {baseline[2], no_cursor_pixels}
                lab.verify(len(transient) >= 3,
                           "embedded: cursor moves through successive positions before leaving the crop")

    pointer(110)
    with monitor(lab) as stream:
        baseline = stream.frame(lab, lambda row: row[:2] == (110, 190) and row[5] != 0)
        lab.probe("PressShortcut", "(s)", "Print")
        lab.wait_for(lambda: lab.probe("ReadPhase3")["freeze"], "screenshot freezes pointer")
        pointer(650)
        frozen = stream.frame(lab)
        lab.verify(frozen[:2] == baseline[:2] and frozen[5] == baseline[5],
                   "screenshot: cursor stays still during region selection")
        stream.frames.clear()
        lab.probe("ClickScreenshotClose", "(b)", True)
        verify_rejoin(stream, baseline, (650, 190), "screenshot dismissal")


try:
    test()
finally:
    lab.cleanup()
