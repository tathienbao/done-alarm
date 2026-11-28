#!/usr/bin/env python3
"""done-alarm: a wristwatch-style alarm for when a long task finishes.

Plays a 4 kHz "beep-beep-beep-beep" and opens an always-on-top popup that
stays until you dismiss it. Works on Windows, WSL, macOS and Linux.

    done-alarm                     # ring with the default message
    done-alarm "Build finished"    # custom message
    make && done-alarm

When stdin carries a JSON object with a "cwd" field (as many tool hooks
send), the folder name is shown in the popup.
"""
import base64, json, math, os, platform, shutil, struct, subprocess, sys, time, wave

__version__ = "1.0.0"


def env(name, default):
    return os.environ.get("DONE_ALARM_" + name, default)


VOLUME = max(0.0, min(1.0, float(env("VOLUME", "0.25"))))
SECONDS = int(env("SECONDS", "20"))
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


def detach(cmd):
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)


def clean(text):
    return "".join(c for c in text if c not in "'\"`$\\")


PS_TEMPLATE = r'''
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
$wav = Join-Path $env:TEMP 'done-alarm.wav'
Copy-Item -LiteralPath '__WAV__' -Destination $wav -Force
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
$l.Text = "__TITLE__`n`n__MSG__"
$l.ForeColor = [System.Drawing.Color]::White
$l.Font = New-Object System.Drawing.Font('Segoe UI', 12)
$l.SetBounds(20, 15, 420, 110)

$b = New-Object System.Windows.Forms.Button
$b.Text = '__BUTTON__'
$b.Font = New-Object System.Drawing.Font('Segoe UI', 11, [System.Drawing.FontStyle]::Bold)
$b.BackColor = [System.Drawing.Color]::FromArgb(196, 52, 52)
$b.ForeColor = [System.Drawing.Color]::White
$b.FlatStyle = 'Flat'
$b.SetBounds(150, 135, 160, 40)
$b.Add_Click({ $f.Close() })
$f.AcceptButton = $b; $f.CancelButton = $b
$f.Controls.AddRange(@($l, $b))

# the beeping stops after a while, the popup stays until dismissed
$t = New-Object System.Windows.Forms.Timer
$t.Interval = __SECONDS__ * 1000
$t.Add_Tick({ $player.Stop(); $t.Stop() })
$t.Start()
$f.Add_Shown({ $f.Activate(); $b.Focus() })
$f.Add_FormClosed({ $player.Stop() })
[void]$f.ShowDialog()
'''


def ring_windows(wav, msg):
    ps = (PS_TEMPLATE.replace("__WAV__", wav.replace("'", "''"))
          .replace("__TITLE__", clean(TITLE))
          .replace("__BUTTON__", clean(BUTTON))
          .replace("__MSG__", clean(msg))
          .replace("__SECONDS__", str(max(1, SECONDS))))
    encoded = base64.b64encode(ps.encode("utf-16-le")).decode()
    exe = shutil.which("powershell.exe") or shutil.which("powershell") \
        or "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
    detach([exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-STA", "-EncodedCommand", encoded])


def sound_loop(player, wav):
    return f'end=$((SECONDS+{SECONDS})); while [ $SECONDS -lt $end ]; do {player} "{wav}"; done'


def ring_macos(wav, msg):
    title, msg, button = clean(TITLE), clean(msg), clean(BUTTON)
    alert = (f'osascript -e \'tell application "System Events" to display alert "{title}" '
             f'message "{msg}" as critical buttons {{"{button}"}} default button 1\'')
    script = f'( {sound_loop("afplay", wav)} ) & P=$!; {alert}; pkill -P $P; kill $P 2>/dev/null; true'
    detach(["/bin/bash", "-c", script])


def ring_linux(wav, msg):
    title, msg, button = clean(TITLE), clean(msg), clean(BUTTON)
    player = next((p for p in ("paplay", "pw-play", "aplay") if shutil.which(p)), None)
    loop = sound_loop(player, wav) if player else "true"
    if shutil.which("zenity"):
        popup = f'zenity --warning --title="done-alarm" --text="{title}\n\n{msg}" --ok-label="{button}"'
    elif shutil.which("kdialog"):
        popup = f'kdialog --title "done-alarm" --sorry "{title}\n\n{msg}"'
    elif shutil.which("notify-send"):
        popup = f'notify-send -u critical "{title}" "{msg}"; wait'
    else:
        popup = "wait"
    script = f'( {loop} ) & P=$!; {popup}; pkill -P $P; kill $P 2>/dev/null; true'
    detach(["/bin/bash", "-c", script])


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

    os.makedirs(CACHE, exist_ok=True)
    forced = "--force" in argv
    args = [a for a in argv if not a.startswith("--")]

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
