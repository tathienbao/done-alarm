#!/usr/bin/env python3
"""done-alarm: a wristwatch-style alarm for when a long task finishes.

Plays a 4 kHz "beep-beep-beep-beep" and opens an always-on-top popup. By
default it rings for up to 5 minutes, then goes quiet and leaves the popup
open, like a phone alarm. The popup lets you set an auto-close time (1 to 60
seconds) instead, which is remembered for the next alarms.
Works on Windows, WSL, macOS and Linux.

    done-alarm                       # ring with the default message
    done-alarm "Build finished"      # custom message
    make && done-alarm

Options:
    --auto-close N       close after N seconds this time (0 = ring up to 5 minutes)
    --set-auto-close N   save N as the default and exit
    --force              ring even if it rang a moment ago

When stdin carries a JSON object with a "cwd" field (as many tool hooks
send), the folder name is shown in the popup.
"""
import base64, json, math, os, platform, shutil, struct, subprocess, sys, time, wave

__version__ = "1.2.2"

MAX_SECONDS = 60
RATE = 44100


def env(name, default):
    return os.environ.get("DONE_ALARM_" + name, default)


VOLUME = max(0.0, min(1.0, float(env("VOLUME", "0.25"))))
FREQ = float(env("FREQ", "4096"))
TITLE = env("TITLE", "Task finished")
BUTTON = env("BUTTON", "Dismiss")
AUTOCLOSE_LABEL = env("AUTOCLOSE_LABEL", "Auto-close after (seconds, 0 = off):")
SETTINGS_BUTTON = env("SETTINGS_BUTTON", "Auto-close...")
DEBOUNCE = float(env("DEBOUNCE", "15"))
RING_LIMIT = max(1, int(env("RING_LIMIT", "300")))  # with no auto-close: stop the sound after 5 min

CACHE = os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache"),
    "done-alarm")
CONFIG = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.environ.get("APPDATA") or os.path.expanduser("~/.config"),
    "done-alarm", "config.json")


def clamp(value):
    return max(0, min(MAX_SECONDS, int(value)))


def load_seconds():
    try:
        with open(CONFIG, encoding="utf-8") as fh:
            return clamp(json.load(fh).get("autoclose_seconds", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def save_seconds(n):
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    with open(CONFIG, "w", encoding="utf-8") as fh:
        json.dump({"autoclose_seconds": clamp(n)}, fh)


def make_wav(path):
    """One second of sound: four short beeps, then silence. Players loop it."""
    frames = bytearray()

    def tone(ms):
        n = int(RATE * ms / 1000)
        ramp = int(RATE * 0.004)  # short fade in/out so the beeps don't click
        for i in range(n):
            gain = min(1.0, i / ramp, (n - i) / ramp)
            t = i / RATE
            # a bit of 3rd harmonic makes it sound like a piezo buzzer
            s = math.sin(2 * math.pi * FREQ * t) + 0.25 * math.sin(2 * math.pi * 3 * FREQ * t)
            frames.extend(struct.pack("<h", int(s / 1.25 * gain * VOLUME * 32767)))

    def silence(ms):
        frames.extend(b"\x00\x00" * int(RATE * ms / 1000))

    for _ in range(4):
        tone(55)
        silence(65)
    silence(1000 - 4 * 120)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))


def is_wsl():
    return "microsoft" in platform.uname().release.lower() or bool(os.environ.get("WSL_DISTRO_NAME"))


def detach(cmd, env_=None):
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env_)
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)


def b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


PS_TEMPLATE = r'''
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
# all text arrives base64-encoded, so it is never parsed as PowerShell source
function D([string]$s) { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($s)) }
$wav = Join-Path $env:TEMP 'done-alarm.wav'
Copy-Item -LiteralPath (D '__WAV__') -Destination $wav -Force
$cfg = D '__CFG__'
$player = New-Object System.Media.SoundPlayer $wav
$player.PlayLooping()

$f = New-Object System.Windows.Forms.Form
$f.Text = 'done-alarm'
$f.TopMost = $true
$f.StartPosition = 'CenterScreen'
$f.FormBorderStyle = 'FixedDialog'
$f.MinimizeBox = $false; $f.MaximizeBox = $false
$f.ClientSize = New-Object System.Drawing.Size(460, 220)
$f.BackColor = [System.Drawing.Color]::FromArgb(24, 24, 27)

$l = New-Object System.Windows.Forms.Label
$l.Text = (D '__TITLE__') + "`n`n" + (D '__MSG__')
$l.ForeColor = [System.Drawing.Color]::White
$l.Font = New-Object System.Drawing.Font('Segoe UI', 12)
$l.SetBounds(20, 15, 420, 95)

$al = New-Object System.Windows.Forms.Label
$al.Text = D '__ACLABEL__'
$al.ForeColor = [System.Drawing.Color]::FromArgb(200, 200, 205)
$al.Font = New-Object System.Drawing.Font('Segoe UI', 10)
$al.SetBounds(20, 124, 330, 24)

$num = New-Object System.Windows.Forms.NumericUpDown
$num.Minimum = 0; $num.Maximum = __MAX__
$num.Value = __SECONDS__
$num.Font = New-Object System.Drawing.Font('Segoe UI', 10)
$num.SetBounds(360, 121, 80, 26)

$b = New-Object System.Windows.Forms.Button
$b.Text = D '__BUTTON__'
$b.Font = New-Object System.Drawing.Font('Segoe UI', 11, [System.Drawing.FontStyle]::Bold)
$b.BackColor = [System.Drawing.Color]::FromArgb(196, 52, 52)
$b.ForeColor = [System.Drawing.Color]::White
$b.FlatStyle = 'Flat'
$b.SetBounds(150, 162, 160, 40)
$b.Add_Click({ $f.Close() })
$f.AcceptButton = $b; $f.CancelButton = $b
$f.Controls.AddRange(@($l, $al, $num, $b))
$b.TabIndex = 0; $num.TabIndex = 1
$f.ActiveControl = $b

# no auto-close: the sound stops after the ring limit, the popup stays
$limit = New-Object System.Windows.Forms.Timer
$limit.Interval = __LIMIT__ * 1000
$limit.Add_Tick({ $limit.Stop(); $player.Stop() })
$limit.Start()

# auto-close: close N seconds after the alarm. Touching the setting means
# someone is here, so it cancels the countdown; the new value is saved for
# the next alarms.
$t = New-Object System.Windows.Forms.Timer
$t.Add_Tick({ $t.Stop(); $f.Close() })
if ($num.Value -gt 0) { $t.Interval = [int]$num.Value * 1000; $t.Start() }
# only real input counts: the box can also get focus by itself when the popup opens
$num.Add_MouseDown({ $t.Stop() })
$num.Add_KeyDown({ $t.Stop() })
$num.Add_ValueChanged({
    $t.Stop()
    [IO.File]::WriteAllText($cfg, '{"autoclose_seconds": ' + [int]$num.Value + '}')
})
$f.Add_Shown({ $f.Activate(); $b.Focus() })
$f.Add_FormClosed({ $player.Stop() })
[void]$f.ShowDialog()
'''


def ring_windows(wav, msg, cfg, seconds):
    ps = (PS_TEMPLATE.replace("__WAV__", b64(wav))
          .replace("__CFG__", b64(cfg))
          .replace("__TITLE__", b64(TITLE))
          .replace("__BUTTON__", b64(BUTTON))
          .replace("__MSG__", b64(msg))
          .replace("__ACLABEL__", b64(AUTOCLOSE_LABEL))
          .replace("__MAX__", str(MAX_SECONDS))
          .replace("__LIMIT__", str(RING_LIMIT))
          .replace("__SECONDS__", str(clamp(seconds))))
    encoded = base64.b64encode(ps.encode("utf-16-le")).decode()
    exe = shutil.which("powershell.exe") or shutil.which("powershell") \
        or "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    detach([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-STA", "-EncodedCommand", encoded])


# The shell script below is constant. Text and paths go in as positional
# arguments or environment variables, so nothing user-supplied is ever parsed
# as shell code. DA_SEC = 0: no auto-close, the sound stops after DA_LIMIT
# seconds and the popup stays.
SCRIPT = (
    'out=$(mktemp); '
    '( if [ "$DA_SEC" -gt 0 ]; then end=$((SECONDS+DA_SEC)); else end=$((SECONDS+DA_LIMIT)); fi; '
    '  while [ $SECONDS -lt $end ]; do "$1" "$2"; done ) & P=$!; '
    'shift 2; '
    '%s >"$out" & Q=$!; '
    'if [ "$DA_SEC" -gt 0 ]; then ( sleep "$DA_SEC"; kill $Q 2>/dev/null ) & fi; '
    'wait $Q; '
    '[ "$DA_WAIT" = 1 ] && wait $P; '  # popup that returns at once: let the sound finish
    'pkill -P $P 2>/dev/null; kill $P 2>/dev/null; '
    # the settings button asks for a new auto-close time and saves it
    'if [ -n "$DA_SETTINGS" ] && grep -qF -- "$DA_SETTINGS" "$out"; then '
    '  n=$(%s); n=$(printf %%s "$n" | tr -cd 0-9); '
    '  if [ -n "$n" ] && [ "$n" -le %d ]; then '
    '    mkdir -p "$(dirname "$DA_CFG")" && printf \'{"autoclose_seconds": %%d}\\n\' "$n" >"$DA_CFG"; '
    '  fi; '
    'fi; '
    'rm -f "$out"; true')


def run_with_sound(player, wav, seconds, popup, *popup_args, blocking=True, picker="true", settings=""):
    if not player:
        player, wav = "sleep", "1"
    script = SCRIPT % (popup, picker, MAX_SECONDS)
    env_ = dict(os.environ, DA_SEC=str(seconds), DA_LIMIT=str(RING_LIMIT), DA_WAIT="0" if blocking else "1",
                DA_CFG=CONFIG, DA_SETTINGS=settings, DA_PROMPT=AUTOCLOSE_LABEL)
    detach(["/bin/bash", "-c", script, "done-alarm", player, wav, *popup_args], env_)


def ring_macos(wav, msg, seconds):
    popup = ('osascript -e "on run argv" '
             '-e "display alert (item 1 of argv) message (item 2 of argv) as critical '
             'buttons {item 4 of argv, item 3 of argv} default button 2" -e "end run" '
             '"$1" "$2" "$3" "$4"')
    picker = ('osascript -e "on run argv" '
              '-e "text returned of (display dialog (item 1 of argv) default answer (item 2 of argv))" '
              '-e "end run" "$DA_PROMPT" "$DA_SEC"')
    run_with_sound("afplay", wav, seconds, popup, TITLE, msg, BUTTON, SETTINGS_BUTTON,
                   picker=picker, settings=SETTINGS_BUTTON)


def ring_linux(wav, msg, seconds):
    player = next((p for p in ("paplay", "pw-play", "aplay") if shutil.which(p)), None)
    text = f"{TITLE}\n\n{msg}"
    if shutil.which("zenity"):
        popup = ('zenity --warning --no-markup --title=done-alarm --text="$1" '
                 '--ok-label="$2" --extra-button="$3"')
        picker = ('zenity --scale --title=done-alarm --text="$DA_PROMPT" '
                  f'--min-value=0 --max-value={MAX_SECONDS} --value="$DA_SEC"')
        return run_with_sound(player, wav, seconds, popup, text, BUTTON, SETTINGS_BUTTON,
                              picker=picker, settings=SETTINGS_BUTTON)
    if shutil.which("kdialog"):
        return run_with_sound(player, wav, seconds, 'kdialog --title done-alarm --sorry "$1"', text)
    if shutil.which("notify-send"):
        return run_with_sound(player, wav, seconds, 'notify-send -u critical -- "$1" "$2"',
                              TITLE, msg, blocking=False)
    run_with_sound(player, wav, seconds, "true", blocking=False)


def read_stdin_cwd():
    if sys.stdin is None or sys.stdin.isatty():
        return None
    try:
        data = json.loads(sys.stdin.read() or "{}")
        return data.get("cwd") if isinstance(data, dict) else None
    except ValueError:
        return None


def main(argv):
    if "-h" in argv or "--help" in argv:
        print(__doc__.strip())
        return
    if "--version" in argv:
        print(__version__)
        return

    forced, seconds, args, it = False, None, [], iter(argv)
    for a in it:
        if a == "--force":
            forced = True
        elif a in ("--auto-close", "--set-auto-close") or a.startswith(("--auto-close=", "--set-auto-close=")):
            value = clamp(a.split("=", 1)[1] if "=" in a else next(it, "0"))
            if a.startswith("--set-"):
                save_seconds(value)
                print(f"auto-close saved: {value or 'never'}")
                return
            seconds = value
        else:
            args.append(a)

    if env("MUTE", "0") == "1":
        return
    if seconds is None:
        seconds = clamp(env("AUTOCLOSE", "")) if env("AUTOCLOSE", "").isdigit() else load_seconds()

    os.makedirs(CACHE, exist_ok=True)
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)

    # several triggers in a row should ring once
    stamp = os.path.join(CACHE, "last")
    try:
        if not forced and time.time() - os.path.getmtime(stamp) < DEBOUNCE:
            return
    except OSError:
        pass
    open(stamp, "w").close()

    if args:
        msg = " ".join(args)
    else:
        cwd = read_stdin_cwd() or os.getcwd()
        name = os.path.basename(cwd.rstrip("/\\")) or cwd
        msg = f"{name}  -  {time.strftime('%H:%M')}"

    wav = os.path.join(CACHE, f"beep_{int(FREQ)}_{int(VOLUME * 100)}.wav")
    if not os.path.exists(wav):
        make_wav(wav)

    if is_wsl():
        def winpath(p):
            return subprocess.run(["wslpath", "-w", p], capture_output=True, text=True).stdout.strip()
        ring_windows(winpath(wav), msg, winpath(CONFIG), seconds)
    elif platform.system() == "Windows":
        ring_windows(wav, msg, CONFIG, seconds)
    elif platform.system() == "Darwin":
        ring_macos(wav, msg, seconds)
    else:
        ring_linux(wav, msg, seconds)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as e:  # an alarm should never fail the command that called it
        print(f"done-alarm: {e}", file=sys.stderr)
    sys.exit(0)
