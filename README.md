# done-alarm

A wristwatch-style alarm for when a long task finishes.

It plays a short 4 kHz "beep-beep-beep-beep" (the classic digital watch
alarm) and opens an always-on-top popup that stays until you dismiss it, so
you notice even when you are in another window.

- Windows, WSL, macOS and Linux
- Python 3 standard library only, no dependencies
- The sound is generated on the fly, volume and pitch are adjustable
- Returns immediately; the alarm runs in the background

## Install

```sh
git clone https://github.com/tathienbao/done-alarm.git
cd done-alarm
./install.sh            # copies it to ~/.local/bin/done-alarm
```

On Windows (without WSL) just run `python done_alarm.py`.

## Usage

```sh
done-alarm                      # popup shows the current folder and time
done-alarm "Backup finished"    # custom message
make release; done-alarm
```

The beeping stops after 20 seconds, the popup stays until you press the
button, Enter or Esc. Dismissing it early stops the sound.

```sh
done-alarm --seconds 10 --auto-close    # beep 10 s, then close by itself
```

## Settings

Environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `DONE_ALARM_VOLUME` | `0.25` | Loudness, 0 to 1 |
| `DONE_ALARM_SECONDS` | `20` | How long it beeps (`--seconds N`) |
| `DONE_ALARM_AUTOCLOSE` | `0` | `1` closes the popup when the beeping stops (`--auto-close`) |
| `DONE_ALARM_FREQ` | `4096` | Pitch in Hz; try `2800` for a softer tone |
| `DONE_ALARM_TITLE` | `Task finished` | Popup heading |
| `DONE_ALARM_BUTTON` | `Dismiss` | Button label |
| `DONE_ALARM_DEBOUNCE` | `15` | Seconds in which repeated calls ring only once (`--force` skips it) |
| `DONE_ALARM_MUTE` | `0` | Set to `1` to silence it |

## Use as a hook

Any tool that can run a command when a job ends can call `done-alarm`. If
the tool sends JSON with a `cwd` field on stdin, the folder name shows up in
the popup:

```sh
echo '{"cwd": "/home/me/project"}' | done-alarm
```

## How it works

| Platform | Sound | Popup |
|---|---|---|
| Windows / WSL | `System.Media.SoundPlayer` via `powershell.exe` | Topmost WinForms window |
| macOS | `afplay` | `osascript` critical alert |
| Linux | `paplay`, `pw-play` or `aplay` | `zenity`, `kdialog` or `notify-send` |

## License

MIT
