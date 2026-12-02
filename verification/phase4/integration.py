"""Run the real UI against the Shell daemon inside the disposable Wayland lab."""
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, os.environ.get("STEALTH_HUD_PHASE2_TESTS", str(HERE.parent / "phase2")))
import integration as lab


def run(mode, target=0):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "app"))
    proc = subprocess.Popen([sys.executable, str(HERE / "ui_driver.py"), mode, str(target)], env=env)
    try:
        if mode == "patched":
            def locate():
                return next((w for w in json.loads(lab.api("ListWindows"))
                             if w.get("app_id") == "io.local.StealthHUD"), None)
            window = lab.wait_for(locate, "desktop app identity")
            frame = lab.wait_for(lambda: (s if (s := lab.labsnapshot(window["id"]))["first_excluded"]
                                         is not None else None), "first rendered frame")
            lab.verify(window["is_excluded"] and window["locked"] and frame["first_excluded"] and
                       frame["map_excluded"], "locked control app is already excluded at map and first frame")
            Path(os.environ["XDG_RUNTIME_DIR"], "self-cloak-verified").touch()
        if mode == "preview":
            lab.wait_for(lambda: proc.poll() is not None, "preview UI test exit", duration=15)
        status = proc.wait(timeout=48)
        lab.verify(status == 0, f"{mode} control app closed and process exited with code {status}")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)


def main():
    lab.wait_for(lab.alive, "daemon")
    lab.wait_for(lambda: lab.probe("ReadPhase3"), "test probe")
    if lab.MODE == "stock":
        run("stock")
    else:
        lab.write_config({"audio": {"future": "kept"}, "ai": {"provider": "future"}})
        assert lab.api("ReloadConfig")
        public = lab.open_window("io.lab.PhaseFour", "Phase Four Public")
        lab.probe("SetOverview", "(b)", False)
        run("patched", public["id"])
        from portal_fixture import PortalFixture
        fixture = PortalFixture(lab)
        try:
            run("preview")
            lab.verify(fixture.closed, "preview sent portal Session.Close")
        finally:
            fixture.close()
    lab.shell.set_strv("enabled-extensions",
                       [ext for ext in lab.shell.get_strv("enabled-extensions") if ext != lab.EXTENSION])
    lab.wait_for(lambda: not lab.alive(), "daemon stopped")
    run("absent")


if __name__ == "__main__":
    try:
        main()
    finally:
        lab.cleanup()
