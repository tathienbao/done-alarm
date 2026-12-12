#!/usr/bin/env python3
"""done-alarm: a wristwatch-style alarm for when a long task finishes.

Plays a 4 kHz "beep-beep-beep-beep" and opens an always-on-top popup.
The alarm rings for a set time (5 seconds by default) and then goes quiet;
the popup stays until you close it, so you can change the ring time for the
next alarms. Works on Windows, WSL, macOS and Linux.

    done-alarm                       # ring with the default message
    done-alarm "Build finished"      # custom message
    make && done-alarm

Options:
    --seconds N       ring for N seconds this time (0 = until stopped, max 5 min)
    --set-seconds N   save N as the ring time for the next alarms and exit
    --force           ring even if it rang a moment ago

When stdin carries a JSON object with a "cwd" field (as many tool hooks
send), the folder name is shown in the popup.
"""
import base64, json, math, os, platform, re, shlex, shutil, struct, subprocess, sys, threading, time, wave

__version__ = "2.0.5"

DEFAULT_SECONDS = 5
MAX_SECONDS = 60
RATE = 44100


def env(name, default):
    return os.environ.get("DONE_ALARM_" + name, default)


def env_number(name, default, lo, hi):
    try:
        return max(lo, min(hi, float(env(name, default))))
    except ValueError:
        return float(default)


VOLUME = env_number("VOLUME", "0.25", 0.0, 1.0)
FREQ = env_number("FREQ", "4096", 200, 12000)
RING_LIMIT = int(env_number("RING_LIMIT", "300", 1, 3600))  # cap for "0 = until stopped"
DEBOUNCE = env_number("DEBOUNCE", "15", 0, 3600)
MAX_MESSAGE = 300  # keeps the PowerShell command line well under its length limit
TITLE = env("TITLE", "Task finished")
STOP_LABEL = env("STOP_BUTTON", "Stop alarm")
STOPPED_LABEL = env("STOPPED_TEXT", "Alarm stopped")
CLOSE_LABEL = env("CLOSE_BUTTON", "Close")
RING_LABEL = env("RING_LABEL", "Ring for (seconds, 0 = until stopped):")
SAVED_HINT = env("SAVED_HINT", "Changes are saved at once and apply to the next alarms.")
SAVED_TEXT = env("SAVED_TEXT", "Saved. Next alarms ring for {n}.")
UNTIL_TEXT = env("UNTIL_TEXT", "until stopped")
SAVE_FAILED = env("SAVE_FAILED_TEXT", "Could not save the setting.")
SETTINGS_LABEL = env("SETTINGS_BUTTON", "Ring time...")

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
            return clamp(json.load(fh)["ring_seconds"])
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return DEFAULT_SECONDS


def save_seconds(n):
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"ring_seconds": clamp(n)}, fh)
    os.replace(tmp, CONFIG)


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
    # pad to exactly one second, so the loop keeps a steady rhythm
    frames.extend(b"\x00\x00" * (RATE - len(frames) // 2))
    tmp = f"{path}.{os.getpid()}.tmp"  # write aside, then rename: never a half-written file
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(frames))
    os.replace(tmp, path)


def is_wsl():
    return "microsoft" in platform.uname().release.lower() or bool(os.environ.get("WSL_DISTRO_NAME"))


def detach(cmd, env_=None):
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env_)
    if os.name != "nt":
        kw["start_new_session"] = True
        subprocess.Popen(cmd, **kw)
        return
    # CREATE_NO_WINDOW, not DETACHED_PROCESS: started from native Windows with no
    # console at all, powershell.exe exits before running a line of the script.
    detached = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
    # A caller that runs us inside a kill-on-close job would kill the popup when we
    # exit, unless it leaves the job; a job that forbids breakaway raises OSError.
    try:
        subprocess.Popen(cmd, creationflags=detached | 0x01000000, **kw)  # CREATE_BREAKAWAY_FROM_JOB
    except OSError:
        subprocess.Popen(cmd, creationflags=detached, **kw)


def b64(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


PS_TEMPLATE = r'''
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
# all text arrives base64-encoded, so it is never parsed as PowerShell source
function D([string]$s) { [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($s)) }
$cfg = D '__CFG__'
$wav = Join-Path $env:TEMP ('done-alarm-' + [IO.Path]::GetFileName((D '__WAV__')))
if (-not (Test-Path -LiteralPath $wav)) { Copy-Item -LiteralPath (D '__WAV__') -Destination $wav -Force }

# one popup at a time: a newer alarm writes its id here and older popups close.
# Shared read/write access, so a popup reading the file never blocks a new one writing it.
$me = [guid]::NewGuid().ToString()
$current = Join-Path $env:TEMP 'done-alarm.current'
function Open-Id($mode, $access) {
    New-Object IO.FileStream($current, $mode, $access, [IO.FileShare]'ReadWrite, Delete')
}
for ($i = 0; $i -lt 20; $i++) {
    try {
        $fs = Open-Id 'Create' 'Write'
        $bytes = [Text.Encoding]::ASCII.GetBytes($me)
        $fs.Write($bytes, 0, $bytes.Length); $fs.Close()
        break
    } catch { Start-Sleep -Milliseconds 50 }
}
function Read-Id {
    try {
        $fs = Open-Id 'Open' 'Read'
        $sr = New-Object IO.StreamReader($fs); $id = $sr.ReadToEnd(); $sr.Close()
        $id.Trim()
    } catch { '' }
}

$player = New-Object System.Media.SoundPlayer $wav
$player.PlayLooping()

$f = New-Object System.Windows.Forms.Form
$f.Text = 'done-alarm'
$f.TopMost = $true
$f.StartPosition = 'CenterScreen'
$f.FormBorderStyle = 'FixedDialog'
$f.MinimizeBox = $false; $f.MaximizeBox = $false
$f.ClientSize = New-Object System.Drawing.Size(460, 230)
$f.BackColor = [System.Drawing.Color]::FromArgb(24, 24, 27)
$font = New-Object System.Drawing.Font('Segoe UI', 10)

$l = New-Object System.Windows.Forms.Label
$l.Text = (D '__TITLE__') + "`n`n" + (D '__MSG__')
$l.ForeColor = [System.Drawing.Color]::White
$l.Font = New-Object System.Drawing.Font('Segoe UI', 12)
$l.UseMnemonic = $false  # show '&' as typed
$l.SetBounds(20, 15, 420, 85)

$rl = New-Object System.Windows.Forms.Label
$rl.Text = D '__RINGLABEL__'
$rl.ForeColor = [System.Drawing.Color]::FromArgb(220, 220, 225)
$rl.Font = $font
$rl.UseMnemonic = $false
$rl.SetBounds(20, 110, 330, 24)

$num = New-Object System.Windows.Forms.NumericUpDown
$num.Minimum = 0; $num.Maximum = __MAX__
$num.Value = __SAVED__
$num.Font = $font
$num.SetBounds(360, 107, 80, 26)

$hint = New-Object System.Windows.Forms.Label
$hint.Text = D '__HINT__'
$hint.ForeColor = [System.Drawing.Color]::FromArgb(140, 140, 150)
$hint.Font = New-Object System.Drawing.Font('Segoe UI', 9)
$hint.UseMnemonic = $false
$hint.SetBounds(20, 136, 420, 20)

function New-Btn($text, $x, $r, $g, $b) {
    $btn = New-Object System.Windows.Forms.Button
    $btn.Text = $text
    $btn.Font = New-Object System.Drawing.Font('Segoe UI', 11, [System.Drawing.FontStyle]::Bold)
    $btn.BackColor = [System.Drawing.Color]::FromArgb($r, $g, $b)
    $btn.ForeColor = [System.Drawing.Color]::White
    $btn.FlatStyle = 'Flat'
    $btn.UseMnemonic = $false
    $btn.SetBounds($x, 172, 200, 42)
    $btn
}
$stop = New-Btn (D '__STOP__') 20 196 52 52
$close = New-Btn (D '__CLOSE__') 240 63 63 70

function Silence {
    $player.Stop()
    $ring.Stop()
    $stop.Enabled = $false
    $stop.Text = D '__STOPPED__'
    $stop.BackColor = [System.Drawing.Color]::FromArgb(63, 63, 70)
}
# save only what the user changed in this popup, so closing an old popup
# never overwrites a newer setting
$script:dirty = $false
function Save {
    if (-not $script:dirty) { return }
    # reading Value also commits a number that is still being typed
    $v = [int]$num.Value
    try {
        [IO.File]::WriteAllText($cfg, '{"ring_seconds": ' + $v + '}')
        $n = if ($v -eq 0) { D '__UNTIL__' } else { "$v s" }
        $hint.Text = (D '__SAVEDTEXT__').Replace('{n}', $n)
        $hint.ForeColor = [System.Drawing.Color]::FromArgb(110, 200, 120)
    } catch {
        $hint.Text = D '__SAVEFAILED__'
        $hint.ForeColor = [System.Drawing.Color]::FromArgb(235, 90, 90)
    }
}

$stop.Add_Click({ Silence })
$close.Add_Click({ $f.Close() })
# no AcceptButton: Enter in the number box must only commit the number
$f.CancelButton = $close
$f.Controls.AddRange(@($l, $rl, $num, $hint, $stop, $close))
$stop.TabIndex = 0; $close.TabIndex = 1; $num.TabIndex = 2
$f.ActiveControl = $stop

# how long this alarm rings; changing the number only affects the next alarms
$ring = New-Object System.Windows.Forms.Timer
$ring.Interval = __SECONDS__ * 1000
$ring.Add_Tick({ Silence })
$ring.Start()

$watch = New-Object System.Windows.Forms.Timer
$watch.Interval = 500
$watch.Add_Tick({
    $now = Read-Id
    if ($now -and $now -ne $me) { $f.Close() }
})
$watch.Start()

$num.Add_ValueChanged({ $script:dirty = $true; Save })
$num.Add_KeyDown({ if ($_.KeyCode -eq 'Enter') { $_.SuppressKeyPress = $true } })
$f.Add_Shown({ $f.Activate() })
$f.Add_FormClosing({ $player.Stop(); Save })
[void]$f.ShowDialog()
'''


def ring_windows(wav, msg, cfg, seconds, saved):
    ps = (PS_TEMPLATE.replace("__WAV__", b64(wav))
          .replace("__CFG__", b64(cfg))
          .replace("__TITLE__", b64(TITLE))
          .replace("__MSG__", b64(msg))
          .replace("__RINGLABEL__", b64(RING_LABEL))
          .replace("__HINT__", b64(SAVED_HINT))
          .replace("__SAVEDTEXT__", b64(SAVED_TEXT))
          .replace("__UNTIL__", b64(UNTIL_TEXT))
          .replace("__SAVEFAILED__", b64(SAVE_FAILED))
          .replace("__STOPPED__", b64(STOPPED_LABEL))
          .replace("__STOP__", b64(STOP_LABEL))
          .replace("__CLOSE__", b64(CLOSE_LABEL))
          .replace("__MAX__", str(MAX_SECONDS))
          .replace("__SAVED__", str(clamp(saved)))
          .replace("__SECONDS__", str(seconds or RING_LIMIT)))
    encoded = base64.b64encode(ps.encode("utf-16-le")).decode()
    exe = shutil.which("powershell.exe") or shutil.which("powershell") \
        or "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    detach([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-STA", "-EncodedCommand", encoded])


# The shell script below is constant. Text and paths go in as positional
# arguments or environment variables, so nothing user-supplied is ever parsed
# as shell code. The sound runs in the background for DA_SEC seconds while the
# popup waits in the foreground; closing the popup stops the sound.
SCRIPT = (
    'out=$(mktemp); '
    'stop_sound() { kill -STOP $P 2>/dev/null; pkill -P $P 2>/dev/null; kill -KILL $P 2>/dev/null; }; '
    # the sound loops until a separate timer stops it after exactly DA_SEC seconds
    # (bash's $SECONDS counts whole seconds, which cut the ring short by up to 1 s)
    '( while :; do "$1" "$2"; done ) & P=$!; '
    '( sleep "$DA_SEC"; stop_sound ) & T=$!; '
    'shift 2; '
    '%s >"$out"; rc=$?; '
    # a popup that returns at once, or failed to open (no display): let the sound finish
    'if [ "$DA_WAIT" = 1 ] || [ $rc -gt 1 ]; then wait $P; fi; '
    'pkill -P $T 2>/dev/null; kill $T 2>/dev/null; stop_sound; '
    # the settings button asks for a new ring time and saves it
    'if [ -n "$DA_SETTINGS" ] && grep -qF -- "$DA_SETTINGS" "$out"; then '
    '  n=$(%s); n=$(printf %%s "$n" | tr -d "[:space:]"); '
    # whole numbers only ("1.5" is rejected, not read as 15); 10# keeps "08" from being octal
    '  case "$n" in ""|*[!0-9]*) n="" ;; esac; '
    '  if [ -n "$n" ] && [ ${#n} -le 3 ] && [ $((10#$n)) -le %d ]; then '
    '    mkdir -p "$(dirname "$DA_CFG")" && printf \'{"ring_seconds": %%d}\\n\' "$((10#$n))" >"$DA_CFG"; '
    '  fi; '
    'fi; '
    'rm -f "$out"; true')


def run_with_sound(player, wav, seconds, saved, popup, *popup_args, blocking=True, picker="true", settings=""):
    if not blocking and seconds == 0:
        seconds = MAX_SECONDS  # nothing to press, so don't ring for minutes
    if not player:
        player, wav = "sleep", "1"
    script = SCRIPT % (popup, picker, MAX_SECONDS)
    env_ = dict(os.environ, DA_SEC=str(seconds or RING_LIMIT), DA_SAVED=str(saved),
                DA_WAIT="0" if blocking else "1", DA_CFG=CONFIG, DA_SETTINGS=settings,
                DA_PROMPT=RING_LABEL)
    detach(["/bin/bash", "-c", script, "done-alarm", player, wav, *popup_args], env_)


# AppleScript run by osascript; the text comes in through argv, never as code
MAC_ALERT = [
    "on run argv",
    "activate",
    "display alert (item 1 of argv) message (item 2 of argv) as critical "
    "buttons {item 4 of argv, item 3 of argv} default button 2",
    "end run",
]
MAC_PICKER = [
    "on run argv",
    "activate",
    "text returned of (display dialog (item 1 of argv) default answer (item 2 of argv))",
    "end run",
]


def osascript(lines, args):
    return "osascript " + " ".join("-e " + shlex.quote(line) for line in lines) + " " + args


def ring_macos(wav, msg, seconds, saved):
    popup = osascript(MAC_ALERT, '"$1" "$2" "$3" "$4"')
    picker = osascript(MAC_PICKER, '"$DA_PROMPT" "$DA_SAVED"')
    run_with_sound("afplay", wav, seconds, saved, popup, TITLE, msg, CLOSE_LABEL, SETTINGS_LABEL,
                   picker=picker, settings=SETTINGS_LABEL)


def ring_linux(wav, msg, seconds, saved):
    player = next((p for p in ("paplay", "pw-play", "aplay") if shutil.which(p)), None)
    text = f"{TITLE}\n\n{msg}"
    if shutil.which("zenity"):
        popup = ('zenity --warning --no-markup --title=done-alarm --text="$1" '
                 '--ok-label="$2" --extra-button="$3"')
        picker = ('zenity --scale --title=done-alarm --text="$DA_PROMPT" '
                  f'--min-value=0 --max-value={MAX_SECONDS} --value="$DA_SAVED"')
        return run_with_sound(player, wav, seconds, saved, popup, text, CLOSE_LABEL, SETTINGS_LABEL,
                              picker=picker, settings=SETTINGS_LABEL)
    if shutil.which("kdialog"):
        return run_with_sound(player, wav, seconds, saved, 'kdialog --title done-alarm --sorry "$1"', text)
    if shutil.which("notify-send"):
        return run_with_sound(player, wav, seconds, saved, 'notify-send -u critical -- "$1" "$2"',
                              TITLE, msg, blocking=False)
    run_with_sound(player, wav, seconds, saved, "true", blocking=False)


def read_stdin_cwd():
    """Hooks pipe a JSON event in. Never wait long: stdin may be an idle or open pipe."""
    if sys.stdin is None or sys.stdin.isatty():
        return None
    box = []

    def reader():
        try:
            box.append(sys.stdin.read())
        except (OSError, ValueError):
            pass

    worker = threading.Thread(target=reader, daemon=True)
    worker.start()
    worker.join(1.0)
    if not box:
        return None
    try:
        data = json.loads(box[0] or "{}")
    except ValueError:
        return None
    cwd = data.get("cwd") if isinstance(data, dict) else None
    return cwd if isinstance(cwd, str) and cwd else None


def folder_name(path):
    parts = [p for p in re.split(r"[\\/]", path) if p]
    return parts[-1] if parts else path


def main(argv):
    if "-h" in argv or "--help" in argv:
        print(__doc__.strip())
        return 0
    if "--version" in argv:
        print(__version__)
        return 0

    forced, seconds, args, it = False, None, [], iter(argv)
    for a in it:
        if a == "--force":
            forced = True
        elif a in ("--seconds", "--set-seconds") or a.startswith(("--seconds=", "--set-seconds=")):
            raw = a.split("=", 1)[1] if "=" in a else next(it, "")
            if not (raw.isascii() and raw.isdigit()):
                print(f"done-alarm: {a.split('=')[0]} needs a number from 0 to {MAX_SECONDS}", file=sys.stderr)
                return 2
            if a.startswith("--set-"):
                save_seconds(int(raw))
                print(f"ring time saved: {clamp(raw) or 'until stopped'}" + (" s" if clamp(raw) else ""))
                return 0
            seconds = clamp(raw)
        else:
            args.append(a)

    if env("MUTE", "0") == "1":
        return 0
    saved = load_seconds()
    if seconds is None:
        seconds = saved

    os.makedirs(CACHE, exist_ok=True)
    os.makedirs(os.path.dirname(CONFIG), exist_ok=True)

    # several triggers in a row should ring once
    stamp = os.path.join(CACHE, "last")
    try:
        if not forced and time.time() - os.path.getmtime(stamp) < DEBOUNCE:
            return 0
    except OSError:
        pass
    open(stamp, "w").close()

    if args:
        msg = " ".join(args)[:MAX_MESSAGE]
    else:
        name = folder_name(read_stdin_cwd() or os.getcwd())[:MAX_MESSAGE]
        msg = f"{name}  -  {time.strftime('%H:%M')}"

    # bump the "v" number whenever make_wav changes: caches (also the copy in
    # the Windows temp folder) are keyed by this name
    wav = os.path.join(CACHE, f"beep_v2_{int(FREQ)}_{int(VOLUME * 100)}.wav")
    if not os.path.exists(wav):
        make_wav(wav)

    if is_wsl():
        def winpath(p):
            return subprocess.run(["wslpath", "-w", p], capture_output=True, text=True).stdout.strip()
        ring_windows(winpath(wav), msg, winpath(CONFIG), seconds, saved)
    elif platform.system() == "Windows":
        ring_windows(wav, msg, CONFIG, seconds, saved)
    elif platform.system() == "Darwin":
        ring_macos(wav, msg, seconds, saved)
    else:
        ring_linux(wav, msg, seconds, saved)
    return 0


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except Exception as e:  # an alarm should never fail the command that called it
        print(f"done-alarm: {e}", file=sys.stderr)
        code = 0
    sys.exit(code)
