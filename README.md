<p align="center"><img src="data/icons/256x256/io.local.StealthHUD.png" alt="Ekhfini logo" width="128"></p>

<h1 align="center">Ekhfini · Stealth HUD</h1>

<p align="center">Private on-screen controls for GNOME screen sharing on Fedora.</p>

Ekhfini, called **Stealth HUD** in the application, combines a patched Mutter compositor, a GNOME Shell extension, and a GTK4 control app. It lets you keep selected windows and a teleprompter visible locally while excluding them from a supported monitor or area screen share.

## Features

- **Window privacy** — Exclude windows, use rules based on app ID or title, and switch between Interview, Work, and Off profiles. The control app protects its own window.
- **Floating controls** — Switch to a hidden window, pin it above ordinary windows on the same workspace, toggle the teleprompter, or freeze the shared pointer.
- **Teleprompter** — Show notes above the primary monitor, adjust the layout, navigate pages, and stream text through D-Bus.
- **Screenshots** — Use GNOME's screenshot interface or the app's silent capture controls. The extension excludes GNOME's screenshot interface from a supported share.
- **Shared pointer** — Freeze its position and shape in the stream while keeping local movement. It returns gradually when released.
- **Recording audio** — Create a digital system-audio input, or combine system audio with the microphone. This is independent of the selected profile.
- **Preview and language** — Inspect a portal screen share in the app and choose English or Arabic in settings.

## Requirements and capture scope

This version targets **Fedora 44 x86_64**, **GNOME Shell 50**, and a **Wayland** session. The compositor patch is based on Fedora's Mutter 50.6-2.fc44 source and produces local 50.6-2.stealth2.fc44 packages. The desktop app uses Python 3, PyGObject, GTK4, and Libadwaita. Live preview also needs the GNOME ScreenCast portal, GStreamer, and the PipeWire GStreamer plugin.

The compositor changes affect supported monitor and area captures through Mutter and PipeWire. Single-window and virtual-monitor capture follow Mutter's ordinary behavior. Verify privacy with a disposable window in your actual sharing application before relying on the result.

## Installation

Installation has three parts. The locally built Mutter RPMs replace system compositor packages. Keep signed Fedora RPMs available offline before installing them.

### 1. Prepare a rollback

Check installed packages and create a backup folder:

~~~bash
rpm -q mutter mutter-common mutter-devkit
mkdir -p "$HOME/mutter-rollback"
~~~

Obtain the official Mutter, Mutter common, and, if installed, Mutter devkit RPMs for the intended rollback version. Availability varies by repository and installed version. Verify the downloaded files:

~~~bash
rpmkeys --checksig "$HOME"/mutter-rollback/*.rpm
~~~

Keep the RPMs available offline and ensure you can access a text console if GNOME cannot start.

### 2. Build and install the compositor patch

Build inside Fedora 44 x86_64 with RPM build tools, cpio, patch, and the source package's build dependencies. Obtain the official Fedora mutter-50.6-2.fc44.src.rpm and verify its SHA-256:

~~~text
00d9e8406577605c1ba4cfad8f8c7fb9d143c62c0e153c11d0c916b3f546aa3b
~~~

From the repository root, build on disk:

~~~bash
BUILD_JOBS=2 ./mutter-patch/build-mutter-rpm.sh /path/to/mutter-50.6-2.fc44.src.rpm
~~~

The RPMs are written under build/rpmbuild/RPMS/. Review the output and install the locally built mutter and mutter-common packages together, including mutter-devkit if it was already installed. Replace these paths with the actual output paths:

~~~bash
sudo dnf upgrade /path/to/mutter-50.6-2.stealth2.fc44.x86_64.rpm \
  /path/to/mutter-common-50.6-2.stealth2.fc44.noarch.rpm \
  /path/to/mutter-devkit-50.6-2.stealth2.fc44.x86_64.rpm
sudo dnf versionlock add mutter mutter-common mutter-devkit
~~~

Omit mutter-devkit from both commands if it is not installed. These RPMs are local builds, rather than Fedora-signed packages. Version locking prevents routine updates from replacing the patch. Re-evaluate it against future Mutter releases before updating.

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

Sign out and sign back in so GNOME loads the compositor and extension. Then enable and check the extension:

~~~bash
gnome-extensions enable stealth-hud@local
gnome-extensions info stealth-hud@local
gdbus call --session --dest org.stealthhud.Daemon \
  --object-path /org/stealthhud/Daemon \
  --method org.stealthhud.Daemon.GetStatus
~~~

The status should report mutter_patch_active as true. Launch **Stealth HUD** from the GNOME app list or run the stealth-hud command.

## Using Ekhfini

1. Open **Windows** and mark a window as excluded. Profiles and rules can match application IDs, title text, or regular expressions.
2. Start sharing the **entire monitor** through the GNOME portal. Use **Live Share Preview** or your sharing app's preview to check what viewers receive.
3. Use the floating control to switch among excluded windows or pin a hidden window above ordinary windows.
4. Configure the **Teleprompter** page to edit notes, appearance, and positioning. The overlay stays local to your session.
5. Under **Stealth & Capture → Recording Audio**, select **System Audio** and turn on the recording input. Choose **System Audio + Microphone** when both are needed. Start a new recording after switching inputs. Turn the input off or use the restore control to return to the prior microphone.
6. Choose **English** or **العربية** under **Stealth & Capture → Appearance & Language**, then close and reopen the app.

During a share, Dash to Dock integration hides an application icon when all its taskbar windows are excluded. If the app has both public and excluded windows, its dock entry retains the public ones. This integration was tested with Dash to Dock 110.

### Default shortcuts

| Shortcut | Action |
| --- | --- |
| Super + Shift + H | Toggle exclusion of the focused window |
| Super + Shift + P | Activate Interview panic mode |
| Super + Shift + T | Show or hide the teleprompter |
| Super + Shift + ↑ / ↓ | Resize the visible teleprompter |
| Super + Shift + ← / → | Navigate teleprompter pages |
| Print or Super + Shift + S | Open GNOME screenshot controls |
| Super + Shift + A | Capture the primary monitor silently |
| F8 | Freeze or unfreeze the shared pointer during a share |

Change shortcuts in **Stealth & Capture**. Pointer freeze preserves the exported pointer while applications may still change their own hover appearance as the local pointer moves.

## Configuration and interfaces

User settings live in ~/.config/stealth-hud/config.json and the language preference in ~/.config/stealth-hud/ui-language. The default silent screenshot directory is ~/Pictures/StealthCaptures. The extension owns the session D-Bus service org.stealthhud.Daemon at /org/stealthhud/Daemon. Method and signal definitions are in [the D-Bus contract](contracts/org.stealthhud.Daemon.xml), and the configuration schema and example are in [contracts/](contracts/).

~~~text
GTK4 / Libadwaita app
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

Use the actual filenames and omit devkit if it was not installed. If GNOME cannot start, use a text console such as Ctrl + Alt + F3. The extension command requires access to a running user session. Restart or sign in again after the package rollback. Remove the user-space app with ./scripts/uninstall-user-app.sh; its configuration is retained.

## Development and verification

| Path | Contents |
| --- | --- |
| [app/](app/) | Python GTK4 and Libadwaita control app |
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

## Known issues and status

- A saved teleprompter visibility setting can cause the overlay to appear on a new login even if it was hidden during the preceding session.
- WhatsApp Web recording quality has been reported as weak or intermittent. The active PipeWire route and browser processing need further comparison on the target machine.
- This repository contains the Phase 1–4 implementation and v10 userspace update. The planned AI copilot, speech recognition, and dual-channel processing are future work.
