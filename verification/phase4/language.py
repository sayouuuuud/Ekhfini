"""Verify the language control across real GTK application restarts."""
import os
from pathlib import Path
import subprocess
import sys

DRIVER = """
import sys
from gi.repository import GLib
from stealth_hud_ui.app import Application
from stealth_hud_ui.language import read_language
from gi.repository import Gtk

class Check(Application):
    failed = False
    tested = False
    def do_activate(self):
        super().do_activate()
        window = self.get_active_window()
        GLib.idle_add(self.check, window)
    def check(self, window):
        try:
            arabic = sys.argv[1] == 'ar'
            assert window.stealth.language.get_title() == ('لغة التطبيق' if arabic else 'App Language')
            assert window.content_page.get_title() == ('النوافذ' if arabic else 'Windows')
            assert window.get_direction() == (Gtk.TextDirection.RTL if arabic else Gtk.TextDirection.LTR)
            assert window.ai.backend.get_title() == ('محرّك الإجابات' if arabic else 'Answer Backend')
            assert window.teleprompter.highlight.get_title() == (
                'تمييز الخلاصة والمصطلحات' if arabic else 'Highlight Key Terms & Opening')
            assert window.teleprompter.highlight.get_active()
            assert not any(button.get_sensitive() for button in window.ai.refine_buttons)
            window.ai.backend.set_selected(3)
            assert window.ai.cli_template.get_visible()
            window.ai.backend.set_selected(0)
            assert not window.ai.cli_template.get_visible()
            window.stealth.language.set_selected(0 if arabic else 1)
            assert read_language() == ('en' if arabic else 'ar')
            self.tested = True
        except Exception:
            import traceback
            traceback.print_exc()
            self.failed = True
        finally:
            window.close()
        return False

app = Check()
status = app.run([sys.argv[0]])
raise SystemExit(1 if app.failed or not app.tested else status)
"""

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "verification" / "phase2"))
import integration as lab

lab.wait_for(lab.alive, "GNOME Shell daemon before GTK launch")
env = dict(os.environ, PYTHONPATH=str(root / "app"))
for language in ("en", "ar", "en"):
    subprocess.run([sys.executable, "-c", DRIVER, language], env=env, check=True, timeout=12)
    print(f"PASS {language}: translated controls, layout direction and persisted switch", flush=True)
