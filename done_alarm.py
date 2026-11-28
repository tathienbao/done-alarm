#!/usr/bin/env python3
"""done-alarm: a wristwatch-style alarm for when a long task finishes.

Plays a 4 kHz "beep-beep-beep-beep" and opens an always-on-top popup that
stays until you dismiss it. Works on Windows, WSL, macOS and Linux.

    done-alarm                     # ring with the default message
    done-alarm "Build finished"    # custom message
    make && done-alarm

Options:
    --seconds N     beep for N seconds (default 20)
    --auto-close    close the popup too when the beeping stops
    --force         ring even if it rang a moment ago

When stdin carries a JSON object with a "cwd" field (as many tool hooks
send), the folder name is shown in the popup.
"""
import base64, json, math, os, platform, shutil, struct, subprocess, sys, time, wave

__version__ = "1.1.0"


def env(name, default):
    return os.environ.get("DONE_ALARM_" + name, default)


VOLUME = max(0.0, min(1.0, float(env("VOLUME", "0.25"))))
SECONDS = max(1, int(env("SECONDS", "20")))
AUTOCLOSE = env("AUTOCLOSE", "0") == "1"
FREQ = float(env("FREQ", "4096"))
TITLE = env("TITLE", "Task finished")
BUTTON = env("BUTTON", "Dismiss")
DEBOUNCE = float(env("DEBOUNCE", "15"))
RATE = 44100

CACHE = os.path.join(
    os.environ.get("XDG_CACHE_HOME") or os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/.cache"),
    "done-alarm")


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
$player = New-Object System.Media.SoundPlayer $wav
$player.PlayLooping()

$f = New-Object System.Windows.Forms.Form
$f.Text = 'done-alarm'
$f.TopMost = $true
$f.StartPosition = 'CenterScreen'
$f.FormBorderStyle = 'FixedDialog'
$f.MinimizeBox = $false; $f.MaximizeBox = $false
$f.ClientSize = New-Object System.Drawing.Size(460, 190)
$f.BackColor = [System.Drawing.Color]::FromArgb(24, 24, 27)

$l = New-Object System.Windows.Forms.Label
$l.Text = (D '__TITLE__') + "`n`n" + (D '__MSG__')
$l.ForeColor = [System.Drawing.Color]::White
$l.Font = New-Object System.Drawing.Font('Segoe UI', 12)
$l.SetBounds(20, 15, 420, 110)

$b = New-Object System.Windows.Forms.Button
$b.Text = D '__BUTTON__'
$b.Font = New-Object System.Drawing.Font('Segoe UI', 11, [System.Drawing.FontStyle]::Bold)
$b.BackColor = [System.Drawing.Color]::FromArgb(196, 52, 52)
$b.ForeColor = [System.Drawing.Color]::White
$b.FlatStyle = 'Flat'
$b.SetBounds(150, 135, 160, 40)
$b.Add_Click({ $f.Close() })
$f.AcceptButton = $b; $f.CancelButton = $b
$f.Controls.AddRange(@($l, $b))

# the beeping stops after a while; the popup stays until dismissed unless auto-close is on
$autoClose = __AUTOCLOSE__
$t = New-Object System.Windows.Forms.Timer
$t.Interval = __SECONDS__ * 1000
$t.Add_Tick({ $player.Stop(); $t.Stop(); if ($autoClose) { $f.Close() } })
$t.Start()
$f.Add_Shown({ $f.Activate(); $b.Focus() })
$f.Add_FormClosed({ $player.Stop() })
[void]$f.ShowDialog()
'''


def ring_windows(wav, msg):
    ps = (PS_TEMPLATE.replace("__WAV__", b64(wav))
          .replace("__TITLE__", b64(TITLE))
          .replace("__BUTTON__", b64(BUTTON))
          .replace("__MSG__", b64(msg))
          .replace("__AUTOCLOSE__", "$true" if AUTOCLOSE else "$false")
          .replace("__SECONDS__", str(SECONDS)))
    encoded = base64.b64encode(ps.encode("utf-16-le")).decode()
    exe = shutil.which("powershell.exe") or shutil.which("powershell") \
        or "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    detach([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-STA", "-EncodedCommand", encoded])


# The shell scripts below are constant. Text and paths go in as positional
# arguments and numbers as environment variables, so nothing user-supplied is
# ever parsed as shell code.
LOOP = 'end=$((SECONDS+DA_SEC)); while [ $SECONDS -lt $end ]; do "$1" "$2"; done'
SCRIPT = (
    '( %s ) & P=$!; shift 2; '
    '%s & Q=$!; '
    'if [ "$DA_AC" = 1 ]; then ( sleep "$DA_SEC"; kill $Q 2>/dev/null ) & fi; '
    'wait $Q; '
    '[ "$DA_WAIT" = 1 ] && wait $P; '  # popup that returns at once: let the sound finish
    'pkill -P $P 2>/dev/null; kill $P 2>/dev/null; true')


def run_with_sound(player, wav, popup, *popup_args, blocking=True):
    script = SCRIPT % (LOOP if player else "true", popup)
    env_ = dict(os.environ, DA_SEC=str(SECONDS), DA_AC="1" if AUTOCLOSE else "0",
                DA_WAIT="0" if blocking else "1")
    detach(["/bin/bash", "-c", script, "done-alarm", player or "true", wav, *popup_args], env_)


def ring_macos(wav, msg):
    popup = ('osascript -e "on run argv" '
             '-e "display alert (item 1 of argv) message (item 2 of argv) as critical '
             'buttons {item 3 of argv} default button 1" -e "end run" "$1" "$2" "$3"')
    run_with_sound("afplay", wav, popup, TITLE, msg, BUTTON)


def ring_linux(wav, msg):
    player = next((p for p in ("paplay", "pw-play", "aplay") if shutil.which(p)), None)
    if shutil.which("zenity"):
        popup = 'zenity --warning --no-markup --title=done-alarm --text="$1" --ok-label="$2"'
        args = (f"{TITLE}\n\n{msg}", BUTTON)
    elif shutil.which("kdialog"):
        popup = 'kdialog --title done-alarm --sorry "$1"'
        args = (f"{TITLE}\n\n{msg}",)
    elif shutil.which("notify-send"):
        popup = 'notify-send -u critical -- "$1" "$2"'
        args = (TITLE, msg)
        return run_with_sound(player, wav, popup, *args, blocking=False)
    else:
        return run_with_sound(player, wav, "true", blocking=False)
    run_with_sound(player, wav, popup, *args)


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
    if env("MUTE", "0") == "1":
        return

    global SECONDS, AUTOCLOSE
    forced, args, it = False, [], iter(argv)
    for a in it:
        if a == "--force":
            forced = True
        elif a == "--auto-close":
            AUTOCLOSE = True
        elif a == "--seconds" or a.startswith("--seconds="):
            value = a.split("=", 1)[1] if "=" in a else next(it, "")
            SECONDS = max(1, int(value))
        else:
            args.append(a)

    os.makedirs(CACHE, exist_ok=True)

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
        win = subprocess.run(["wslpath", "-w", wav], capture_output=True, text=True).stdout.strip()
        ring_windows(win, msg)
    elif platform.system() == "Windows":
        ring_windows(wav, msg)
    elif platform.system() == "Darwin":
        ring_macos(wav, msg)
    else:
        ring_linux(wav, msg)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception as e:  # an alarm should never fail the command that called it
        print(f"done-alarm: {e}", file=sys.stderr)
    sys.exit(0)
