# done-alarm

A wristwatch-style alarm for when a long task finishes.

It plays a short 4 kHz "beep-beep-beep-beep" (the classic digital watch alarm)
and opens an always-on-top popup, so you notice even when you are in another
window.

- Windows, WSL, macOS and Linux
- One Python 3 file, standard library only
- Rings for up to 5 minutes, then goes quiet and leaves the popup open
- Optional auto-close (1 to 60 seconds), set from the popup and remembered
- Returns immediately; the alarm runs in the background

## Requirements

| Platform | You need | Check it with |
|---|---|---|
| WSL | Python 3 (preinstalled on Ubuntu) and Windows interop (on by default) | `python3 --version` and `/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -Command "echo ok"` |
| Windows | Python 3 from python.org or `winget install Python.Python.3.12` | `python --version` |
| macOS | Python 3 (`xcode-select --install` if missing); `afplay` and `osascript` are built in | `python3 --version` |
| Linux | Python 3, a sound player and `zenity` for the popup | `python3 --version`, `command -v paplay pw-play aplay`, `command -v zenity` |

Linux packages:

```sh
sudo apt install zenity pulseaudio-utils      # Debian, Ubuntu
sudo dnf install zenity pulseaudio-utils      # Fedora
sudo pacman -S zenity libpulse                # Arch
```

Without `zenity` it falls back to `kdialog`, then to `notify-send` (sound only,
no popup to dismiss).

## Install

### WSL, macOS, Linux

```sh
git clone https://github.com/tathienbao/done-alarm.git
cd done-alarm
./install.sh
```

This copies the script to `~/.local/bin/done-alarm`. If the installer prints
`note: add ~/.local/bin to your PATH`, run the line for your shell, then open a
new terminal:

```sh
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc   # bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc    # zsh (macOS default)
```

To install somewhere else: `PREFIX=/usr/local sudo -E ./install.sh` installs to
`/usr/local/bin/done-alarm`.

### Windows (without WSL)

```powershell
git clone https://github.com/tathienbao/done-alarm.git
cd done-alarm
python done_alarm.py --force "it works"
```

There is no installer; call the script by its full path, for example
`python C:\Users\you\done-alarm\done_alarm.py`.

### Check that it works

```sh
done-alarm --force "it works"
```

You should hear the beeping and see the popup. `--force` matters when testing:
without it, a second call within 15 seconds of the last one stays silent on
purpose (see `DONE_ALARM_DEBOUNCE`).

## Usage

```sh
done-alarm                          # popup shows the current folder and time
done-alarm "Backup finished"        # custom message
cargo build --release; done-alarm   # ring when the build ends, whatever the result
npm test && done-alarm "Tests passed" || done-alarm --force "Tests FAILED"
tail --pid=12345 -f /dev/null; done-alarm "Process 12345 ended"   # Linux/WSL: wait for a running process
```

How the alarm ends:

- **Default (auto-close off):** it rings for up to 5 minutes, then the sound
  stops and the popup stays until you press the button, Enter or Esc.
  Dismissing it earlier stops the sound at once.
- **Auto-close on (1 to 60 s):** after that many seconds the sound stops and the
  popup closes by itself.

Setting auto-close:

- **From the popup.** Windows and WSL: change the number next to "Auto-close
  after"; 0 turns it off. Touching the number cancels the countdown of the
  popup you are looking at, so it stays open until you dismiss it. macOS and
  Linux (zenity): press **Auto-close...** and enter the number. The value is
  saved and used from the next alarm on.
- **From the command line:** `done-alarm --set-auto-close 10` saves 10 seconds;
  `done-alarm --set-auto-close 0` turns it off.
- **For one run only:** `done-alarm --auto-close 10`.

The saved value lives in `~/.config/done-alarm/config.json`
(`%APPDATA%\done-alarm\config.json` on Windows).

### Options

| Option | Meaning |
|---|---|
| `--auto-close N` | Close after N seconds this time (0 = off, max 60) |
| `--set-auto-close N` | Save N as the default and exit |
| `--force` | Ring even if it rang less than 15 seconds ago |
| `--version`, `--help` | |

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `DONE_ALARM_VOLUME` | `0.25` | Loudness, 0 to 1 |
| `DONE_ALARM_FREQ` | `4096` | Pitch in Hz; try `2800` for a softer tone |
| `DONE_ALARM_RING_LIMIT` | `300` | Seconds it rings when auto-close is off |
| `DONE_ALARM_AUTOCLOSE` | unset | Seconds, 0 to 60; when set it overrides the saved value |
| `DONE_ALARM_DEBOUNCE` | `15` | Seconds in which repeated calls ring only once |
| `DONE_ALARM_TITLE` | `Task finished` | Popup heading |
| `DONE_ALARM_BUTTON` | `Dismiss` | Dismiss button label |
| `DONE_ALARM_AUTOCLOSE_LABEL` | `Auto-close after (seconds, 0 = off):` | Auto-close label and prompt |
| `DONE_ALARM_SETTINGS_BUTTON` | `Auto-close...` | Settings button label (macOS, Linux) |
| `DONE_ALARM_MUTE` | `0` | `1` silences it completely |

## Use as a hook

Any tool that can run a command when a job ends can call `done-alarm`. If the
tool sends JSON with a `cwd` field on stdin, the folder name shows up in the
popup:

```sh
echo '{"cwd": "/home/me/project"}' | done-alarm --force
```

Use the full path (`~/.local/bin/done-alarm`) in hook settings, since hooks
often run without your shell's PATH.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Nothing happens on a second try | The 15 s debounce; add `--force` |
| WSL: no popup, no sound | Run the `powershell.exe ... "echo ok"` check above; if it fails, interop is off (`[interop] enabled=true` in `/etc/wsl.conf`, then `wsl --shutdown` from Windows) |
| Linux: popup but no sound | Install a player (`pulseaudio-utils` or `alsa-utils`) |
| Linux: sound but no popup | Install `zenity` |
| Too loud or too shrill | `DONE_ALARM_VOLUME=0.15`, `DONE_ALARM_FREQ=2800` |

## Uninstall

```sh
rm -f ~/.local/bin/done-alarm
rm -rf ~/.cache/done-alarm ~/.config/done-alarm
```

On Windows, delete the cloned folder and `%APPDATA%\done-alarm`.

## How it works

| Platform | Sound | Popup |
|---|---|---|
| Windows / WSL | `System.Media.SoundPlayer` via `powershell.exe` | Topmost WinForms window |
| macOS | `afplay` | `osascript` critical alert |
| Linux | `paplay`, `pw-play` or `aplay` | `zenity`, `kdialog` or `notify-send` |

The beep is generated as a WAV file on first use and cached in
`~/.cache/done-alarm`. Text is passed to PowerShell base64-encoded and to shell
commands as arguments, never as code.

## License

MIT
