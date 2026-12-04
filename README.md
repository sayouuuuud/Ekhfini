<p align="center"><img src="data/icons/256x256/io.local.StealthHUD.png" alt="Ekhfini logo" width="128"></p>

<h1 align="center">Ekhfini · Stealth HUD</h1>

<p align="center">Private on-screen controls, live teleprompter, and dual-mode AI companion for GNOME screen sharing on Fedora.</p>

Ekhfini, called **Stealth HUD** in the application, combines a patched Mutter compositor, a GNOME Shell extension, and a GTK4 / Libadwaita control app. It lets you keep selected windows, a live voice-following teleprompter, and an AI companion visible locally while excluding them from a supported monitor or area screen share.

## Features

- **Window privacy & standby on login** — Exclude windows, define rules by app ID, title, or regex, switch between Interview, Work, and Off profiles, and optionally start quiet in standby on login. The control app protects its own window.
- **Draggable floating control** — An animated floating launcher ball that can be dragged anywhere on screen with adaptive menu placement (automatically flipping left or right near screen edges) to switch hidden windows, pin them above normal windows, toggle the teleprompter, or freeze the shared pointer.
- **Teleprompter with word-matching Voice-Follow** — Dock under the camera or drag/pin anywhere on screen, adjust typography and opacity, stream text over D-Bus, and follow your live speech word-by-word using local **Vosk** (`ctypes`) with automatic read-word dimming, line scrolling, and improvisation stability.
- **Dual-mode AI Companion (Interview & Assessment)** —
  - **Interview Mode**: Dual-channel PipeWire audio capture (Interviewer system playback + Candidate microphone) with Groq Whisper STT, automatic audio device reconnection, and low-latency Gemini streaming (with automatic fallback to backup Gemini or Groq chat models). Answers in natural first-person speech grounded in your `.md` resume/project notes, with echo and interviewer backchannel filtering so your own voice never overwrites the teleprompter.
  - **Assessment Mode**: Direct, concise, fact-dense answers for exams and video assessments. Keeps the microphone dedicated solely to local Vosk voice-following and locks the teleprompter against accidental audio overwrites while you record or improvise.
- **Fast Screen Vision (`Solve Screen`)** — Captures the screen silently, compresses it in memory (JPEG ≤ 1280 px), and streams low-latency Gemini vision answers (`thinkingBudget: 0` on Gemini 2.5 Flash) tailored to the active AI mode.
- **Transcript export & performance review** — Save timestamped session transcripts as Markdown (`~/Documents/Ekhfini-Transcripts`) and generate Gemini-powered post-interview performance reviews.
- **Screenshots & shared pointer** — Silent capture or GNOME's screenshot interface excluded from shares, plus shared pointer freeze/unfreeze with gradual return.
- **Recording audio** — Create a digital system-audio input or mix system audio with your microphone independently of the active profile.
- **Live share preview & bilingual UI** — Inspect a portal screen share inside the app and switch between **English** and **العربية**.

## Requirements and capture scope

This version targets **Fedora 44 x86_64**, **GNOME Shell 50**, and a **Wayland** session. The compositor patch is based on Fedora's `mutter-50.6-2.fc44` source and produces local `50.6-2.stealth2.fc44` packages. The desktop app uses Python 3, PyGObject, GTK4, Libadwaita, and `httpx` (for the AI Companion). Live preview also needs the GNOME ScreenCast portal, GStreamer, and the PipeWire GStreamer plugin.

The compositor changes affect supported monitor and area captures through Mutter and PipeWire. Single-window and virtual-monitor capture follow Mutter's ordinary behavior. Verify privacy with a disposable window in your actual sharing application before relying on the result.

## Installation

Installation has three core parts plus an optional user-space Vosk setup for word-matching Voice-Follow. The locally built Mutter RPMs replace system compositor packages; keep signed Fedora RPMs available offline before installing them.

### 1. Prepare a rollback

Check installed packages and create a backup folder:

~~~bash
rpm -q mutter mutter-common mutter-devkit
mkdir -p "$HOME/mutter-rollback"
~~~

Obtain the official Mutter, Mutter common, and, if installed, Mutter devkit RPMs for the intended rollback version. Verify the downloaded files:

~~~bash
rpmkeys --checksig "$HOME"/mutter-rollback/*.rpm
~~~

Keep the RPMs available offline and ensure you can access a text console if GNOME cannot start.

### 2. Build and install the compositor patch

Build inside Fedora 44 x86_64 with RPM build tools, `cpio`, `patch`, and the source package's build dependencies. Obtain the official Fedora `mutter-50.6-2.fc44.src.rpm` and verify its SHA-256:

~~~text
00d9e8406577605c1ba4cfad8f8c7fb9d143c62c0e153c11d0c916b3f546aa3b
~~~

From the repository root, build on disk:

~~~bash
BUILD_JOBS=2 ./mutter-patch/build-mutter-rpm.sh /path/to/mutter-50.6-2.fc44.src.rpm
~~~

The RPMs are written under `build/rpmbuild/RPMS/`. Review the output and install the locally built `mutter` and `mutter-common` packages together, including `mutter-devkit` if it was already installed:

~~~bash
sudo dnf upgrade /path/to/mutter-50.6-2.stealth2.fc44.x86_64.rpm \
  /path/to/mutter-common-50.6-2.stealth2.fc44.noarch.rpm \
  /path/to/mutter-devkit-50.6-2.stealth2.fc44.x86_64.rpm
sudo dnf versionlock add mutter mutter-common mutter-devkit
~~~

Omit `mutter-devkit` from both commands if it is not installed. Version locking prevents routine updates from replacing the patch.

### 3. Install the extension and app

From the repository root:

~~~bash
glib-compile-schemas --strict extension/stealth-hud@local/schemas
(
  cd extension/stealth-hud@local
  zip -qr /tmp/stealth-hud-extension.zip extension.js metadata.json stylesheet.css schemas src
)
gnome-extensions install --force /tmp/stealth-hud-extension.zip
./scripts/install-user-app.sh
~~~

Sign out and sign back in so GNOME loads the compositor and extension. Then enable and verify the extension:

~~~bash
gnome-extensions enable stealth-hud@local
gnome-extensions info stealth-hud@local
gdbus call --session --dest org.stealthhud.Daemon \
  --object-path /org/stealthhud/Daemon \
  --method org.stealthhud.Daemon.GetStatus
~~~

The status should report `mutter_patch_active` as `true`. Launch **Ekhfini** from the GNOME app list or run `stealth-hud`.

### 4. Optional: Install user-space Vosk for word-matching Voice-Follow

No `sudo` or `pip` required — Ekhfini loads `libvosk.so` directly via Python `ctypes`:

~~~bash
VOSK_DIR="$HOME/.local/share/stealth-hud/vosk"
TMP_DIR="/tmp/ekhfini-vosk-dl"
mkdir -p "$VOSK_DIR" "$TMP_DIR"
curl -fL "https://github.com/alphacep/vosk-api/releases/download/v0.3.45/vosk-linux-x86_64-0.3.45.zip" -o "$TMP_DIR/libvosk.zip"
unzip -oq "$TMP_DIR/libvosk.zip" -d "$TMP_DIR/lib"
cp "$TMP_DIR/lib/vosk-linux-x86_64-0.3.45/libvosk.so" "$VOSK_DIR/libvosk.so"
curl -fL "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip" -o "$TMP_DIR/model.zip"
unzip -oq "$TMP_DIR/model.zip" -d "$VOSK_DIR"
rm -rf "$TMP_DIR"
~~~

## Using Ekhfini

1. **Hide windows** — Open **Windows** and mark windows as excluded, or configure automatic rules under **Profiles & Rules**.
2. **Verify your share** — Start sharing the **entire monitor** through the GNOME portal and confirm with **Live Share Preview** or your meeting app's preview.
3. **Floating control & teleprompter** — Drag the floating ball or teleprompter top bar anywhere on screen, and edit notes or layout on the **Teleprompter** page.
4. **AI Companion** — Open **AI Companion**, save your Groq API key for live listening, pick an **Answer Backend**, attach your `.md` resume/project context file, and select your **AI Mode**:
   - **Interview Mode** for live interviews (first-person humanized answers, `.md` context active for both speech and `Solve Screen`, echo/backchannel protection).
   - **Assessment Mode** for exams and video assessments (direct concise answers, teleprompter locked against background/improvised speech, local Vosk tracking active).
5. **Recording audio** — Under **Stealth & Capture → Recording Audio**, enable **System Audio** or **System Audio + Microphone** as needed.
6. **Language** — Choose **English** or **العربية** under **Stealth & Capture → Appearance & Language**, then close and reopen the app.

During a share, Dash to Dock integration hides an application icon when all its taskbar windows are excluded. If the app has both public and excluded windows, its dock entry retains the public ones (tested with Dash to Dock 110).

### AI answer backends

In **AI Companion → Answer Backend**, choose **API (Gemini / Groq)** or an installed CLI. Groq still transcribes live audio. The selected answer backend receives the transcript or question and any context you supply. **Solve Screen** requires an answer backend that accepts images.

| Backend | Setup |
| --- | --- |
| API (Gemini / Groq) | Save both API keys for live listening. Gemini handles answers and screen images. |
| ChatGPT (Codex CLI) | Install and sign in to the official `codex` CLI. Ekhfini runs read-only `codex exec` with shell tools disabled, and can pass a screen image. |
| Antigravity CLI | Install and sign in to the official `agy` CLI. In its permission settings, deny `command(*)`, `read_file(*)`, and `write_file(*)`. Ekhfini launches it in sandboxed plan mode. The default preset accepts text. |
| Custom CLI | Enter the executable and arguments in **CLI Command Template**. Configure an executable you trust. Ekhfini parses arguments directly and supplies the prompt over stdin unless the command uses `{prompt}`. Available placeholders include `{system_prompt}`, `{model}`, and `{image_path}`. |

Use **Run Pre-Flight Check** to check the GNOME daemon, briefly sample both audio sources without saving or uploading the samples, detect Vosk, and verify the provider connections. **Daily Provider Usage (UTC)** shows Groq's latest available quota headers and measured transcription time, plus Gemini requests counted by Ekhfini. **Shorter**, **Deeper**, and **My Project** revise the latest answer from the app or floating controls. **Teleprompter → Highlight Key Terms & Opening** enables color cues for unread text.

### Default shortcuts

| Shortcut | Action |
| --- | --- |
| `Super + Alt + H` | Toggle exclusion of the focused window |
| `Super + Alt + P` | Activate Interview panic mode |
| `Super + Alt + T` | Show or hide the teleprompter |
| `Super + Alt + ↑ / ↓` | Shrink or expand the visible teleprompter |
| `Super + Alt + ← / →` | Previous or next teleprompter page |
| `Super + Alt + X` | Capture a selected screen region |
| `Super + Alt + A` | Capture the primary monitor silently |
| `Super + Alt + Return` | AI: Answer Now |
| `Ctrl + Super + Alt` | AI: Solve Screen |
| `Super + Alt + B` | AI: Switch Answer Style |
| `F8` | Freeze or unfreeze the shared pointer during a share |

Change shortcuts in **Stealth & Capture**. Pointer freeze preserves the exported pointer while applications may still change their own hover appearance as the local pointer moves.

## Configuration and interfaces

- Main settings: `~/.config/stealth-hud/config.json`
- UI language preference: `~/.config/stealth-hud/ui-language`
- AI Companion settings & keys: `~/.config/stealth-hud/ai_settings.json` and `~/.config/stealth-hud/ai_secrets.json` (mode `0600`)
- Daily AI provider usage: `~/.config/stealth-hud/ai_usage.json` (mode `0600`)
- Optional local Vosk runtime & model: `~/.local/share/stealth-hud/vosk/`
- Default silent screenshots: `~/Pictures/StealthCaptures`
- Saved AI transcripts & reviews: `~/Documents/Ekhfini-Transcripts`
- Session D-Bus service: `org.stealthhud.Daemon` at `/org/stealthhud/Daemon` ([D-Bus contract](contracts/org.stealthhud.Daemon.xml), [schemas](contracts/))

~~~text
GTK4 / Libadwaita app (+ local Vosk ctypes / Groq STT / Gemini streaming)
        ↕ session D-Bus
GNOME Shell extension and local overlays
        ↕ Meta / Clutter APIs
Patched Mutter → filtered monitor or area stream → PipeWire
~~~

## Offline rollback

If you need to restore Fedora's compositor, disable the extension when a GNOME session is available, remove the version locks, and downgrade using the signed RPMs saved earlier:

~~~bash
gnome-extensions disable stealth-hud@local
sudo dnf versionlock delete mutter mutter-common mutter-devkit
sudo dnf downgrade --disablerepo='*' /path/to/official/mutter.rpm \
  /path/to/official/mutter-common.rpm /path/to/official/mutter-devkit.rpm
~~~

Use the actual filenames and omit `devkit` if it was not installed. If GNOME cannot start, use a text console such as `Ctrl + Alt + F3`. Restart or sign in again after the package rollback. Remove the user-space app with `./scripts/uninstall-user-app.sh`; its configuration is retained.

## Development and verification

| Path | Contents |
| --- | --- |
| [app/](app/) | Python GTK4 and Libadwaita control app, AI companion, and Vosk Voice-Follow |
| [extension/](extension/stealth-hud@local/) | GNOME Shell extension and GSettings schema |
| [mutter-patch/](mutter-patch/) | Fedora spec patch, compositor patches, and RPM build script |
| [contracts/](contracts/) | JSON configuration and D-Bus contracts |
| [verification/](verification/) | Fedora, GNOME Shell, PipeWire, and UI verification scripts |

Integration scripts require a prepared Fedora test environment, Mutter test sources, GNOME Shell, and PipeWire development tools. Examples:

~~~bash
bash verification/phase3/run-lab.sh patched /path/to/mutter-source /path/to/lab
bash verification/phase4/run-lab.sh patched /path/to/mutter-source /path/to/lab
bash verification/hotfix/run-screenshot.sh /path/to/mutter-source /path/to/lab
bash verification/hotfix/run-quick-ui.sh /path/to/mutter-source /path/to/lab
bash verification/audio/mix-lab.sh /absolute/path/to/app/stealth_hud_ui/audio_mix.py /path/to/lab
~~~

The Fedora lab used a virtual Wayland monitor and software rendering. Check hardware-specific capture and third-party applications in the target session.

## Known issues

- WhatsApp Web recording quality has been reported as weak or intermittent; the active PipeWire route and browser audio processing may require tuning per device.
- Single-window and virtual-monitor screen shares follow stock Mutter behavior rather than monitor/area exclusion.
