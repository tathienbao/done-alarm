# done-alarm

A wristwatch-style alarm for when a long task finishes.

It plays a short 4 kHz "beep-beep-beep-beep" (the classic digital watch alarm)
and opens an always-on-top popup, so you notice even when you are in another
window.

- Windows, WSL, macOS and Linux
- One Python 3 file, standard library only
- Rings for 5 seconds by default, then goes quiet; the popup stays until you close it
- Separate **Stop alarm** and **Close** buttons, so you can silence it and still
  change settings
- Ring time (0 to 60 seconds) set from the popup and remembered for the next alarms
- Pick the sound: the built-in beep or any of the system's own sounds (Windows'
  Alarm01 to 10, chimes, Ring01..., macOS' Glass, Ping..., freedesktop's sounds on Linux)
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

### The popup

| Control | What it does |
|---|---|
| **Stop alarm** | Silences this alarm. The window stays open. |
| **Close** (or Esc) | Silences and closes the window. |
| **Ring for (seconds)** | How long the next alarms ring: 1 to 60, or 0 = until you stop it (at most 5 minutes). Default 5. Saved as soon as you change it, with no save button: the line below turns green and reads "Saved. Next alarms ring for N s." It never changes the alarm that is ringing now. |
| **Sound** (Windows, WSL) | `beep` or one of the sounds in `C:\Windows\Media`. Picking one plays it at once (in place of the ringing sound, or once if the alarm was stopped) and saves it for the next alarms. |

When the ring time runs out the sound stops and the window stays, so you can
still read it and change the setting. A new alarm replaces the previous window
(Windows and WSL), so windows do not pile up.

On macOS and Linux the popup is a system dialog with **Close** and
**Ring time...**; the second one stops the sound and asks for the new number.
The sound is chosen from the command line there (`--set-sound`).

The settings are stored in `~/.config/done-alarm/config.json`
(`%APPDATA%\done-alarm\config.json` on Windows). From the command line:

```sh
done-alarm --set-seconds 10    # save 10 seconds for the next alarms
done-alarm --set-seconds 0     # ring until stopped (max 5 minutes)
done-alarm --seconds 20        # this alarm only
done-alarm --list-sounds       # the sounds you can pick; * marks the saved one
done-alarm --set-sound chimes  # save a sound for the next alarms
done-alarm --set-sound beep    # back to the built-in beep
done-alarm --sound Alarm03     # this alarm only
```

The sounds are the files of the system's own sound folder that its player can
loop: `C:\Windows\Media\*.wav` on Windows and WSL, `/System/Library/Sounds/*.aiff`
on macOS, `/usr/share/sounds/freedesktop/stereo` on Linux (`.oga` needs `paplay`
or `pw-play`; with `aplay` only `.wav`). If a saved sound is gone, the alarm
plays the beep and says so on stderr.

### Options

| Option | Meaning |
|---|---|
| `--seconds N` | Ring for N seconds this time (0 to 60; 0 = until stopped) |
| `--set-seconds N` | Save N as the ring time and exit |
| `--sound NAME` | Play NAME this time |
| `--set-sound NAME` | Save NAME as the sound and exit |
| `--list-sounds` | List the sounds and exit |
| `--force` | Ring even if it rang less than 15 seconds ago |
| `--version`, `--help` | |

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `DONE_ALARM_VOLUME` | `0.25` | Loudness, 0 to 1 |
| `DONE_ALARM_FREQ` | `4096` | Pitch of the beep in Hz; try `2800` for a softer tone |
| `DONE_ALARM_RING_LIMIT` | `300` | Seconds it rings when the ring time is 0 |
| `DONE_ALARM_DEBOUNCE` | `15` | Seconds in which repeated calls ring only once |
| `DONE_ALARM_MUTE` | `0` | `1` silences it completely |
| `DONE_ALARM_TITLE` | `Task finished` | Popup heading |
| `DONE_ALARM_STOP_BUTTON` | `Stop alarm` | Button labels and texts, for translating the popup |
| `DONE_ALARM_STOPPED_TEXT` | `Alarm stopped` | |
| `DONE_ALARM_CLOSE_BUTTON` | `Close` | |
| `DONE_ALARM_RING_LABEL` | `Ring for (seconds, 0 = until stopped):` | |
| `DONE_ALARM_SAVED_HINT` | `Changes are saved at once and apply to the next alarms.` | |
| `DONE_ALARM_SAVED_TEXT` | `Saved. Next alarms ring for {n}.` | |
| `DONE_ALARM_UNTIL_TEXT` | `until stopped` | |
| `DONE_ALARM_SAVE_FAILED_TEXT` | `Could not save the setting.` | |
| `DONE_ALARM_SETTINGS_BUTTON` | `Ring time...` | macOS and Linux only |
| `DONE_ALARM_SOUND_LABEL` | `Sound:` | Windows and WSL |
| `DONE_ALARM_SOUND_SAVED_TEXT` | `Saved. Next alarms play {s}.` | Windows and WSL |
| `DONE_ALARM_CONFIG` | see above | Path of config.json |

The ring time is not an environment variable on purpose: it is set in the
popup or with `--set-seconds`, and nothing silently overrides it.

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
| Too loud or too shrill | Pick another sound (`--list-sounds`), or `DONE_ALARM_VOLUME=0.15`, `DONE_ALARM_FREQ=2800` for the beep |

## Tests

```sh
python3 -m unittest discover -s tests -v
```

The popups need a desktop, so the tests check the platform scripts without
one: the PowerShell script is parsed, the AppleScript is compiled (on macOS),
and the bash script runs for real against fake popup and player commands.
GitHub Actions runs them on Ubuntu, macOS and Windows for every push.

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
