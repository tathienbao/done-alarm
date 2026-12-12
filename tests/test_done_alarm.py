"""Tests for done_alarm.py. Standard library only: python -m unittest discover -s tests -v

The popups themselves need a desktop, so the platform scripts are checked
without one: the PowerShell script is parsed, the AppleScript is compiled,
and the bash script runs for real with fake popup and player commands.
"""
import base64, json, os, shlex, shutil, subprocess, sys, tempfile, time, unittest, wave
import io
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import done_alarm as da  # noqa: E402

LQ, RQ = "\N{LEFT DOUBLE QUOTATION MARK}", "\N{RIGHT DOUBLE QUOTATION MARK}"
NASTY = 'x"; touch PWNED; "$(touch PWNED2)`touch PWNED3` ' + LQ + "; calc; " + RQ + " & R&D"


class Capture:
    def __init__(self):
        self.cmd, self.env = None, None

    def __call__(self, cmd, env_=None):
        self.cmd, self.env = list(cmd), env_


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._config = da.CONFIG
        da.CONFIG = os.path.join(self.tmp, "cfg", "config.json")
        self.addCleanup(setattr, da, "CONFIG", self._config)
        self._detach = da.detach
        self.capture = Capture()
        da.detach = self.capture
        self.addCleanup(setattr, da, "detach", self._detach)


class CoreTests(Base):
    def test_default_ring_time_is_5(self):
        self.assertEqual(da.load_seconds(), 5)

    def test_save_and_load(self):
        da.save_seconds(12)
        self.assertEqual(da.load_seconds(), 12)
        with open(da.CONFIG) as fh:
            self.assertEqual(json.load(fh), {"ring_seconds": 12})

    def test_clamp(self):
        self.assertEqual(da.clamp(999), 60)
        self.assertEqual(da.clamp(-3), 0)

    def test_broken_config_falls_back_to_default(self):
        os.makedirs(os.path.dirname(da.CONFIG))
        for content in ['{"ring_seconds": 1e999}', "not json", "{}", '{"ring_seconds": "x"}', "[]"]:
            with open(da.CONFIG, "w") as fh:
                fh.write(content)
            self.assertEqual(da.load_seconds(), 5, content)

    def test_folder_name(self):
        self.assertEqual(da.folder_name("/home/me/proj/"), "proj")
        self.assertEqual(da.folder_name("C:\\Users\\me\\proj"), "proj")

    def test_cli_set_seconds(self):
        self.assertEqual(da.main(["--set-seconds", "7"]), 0)
        self.assertEqual(da.load_seconds(), 7)
        self.assertEqual(da.main(["--set-seconds=0"]), 0)
        self.assertEqual(da.load_seconds(), 0)

    def test_cli_rejects_bad_numbers(self):
        for bad in ["abc", "1.5", "-1", "\N{SUPERSCRIPT TWO}", ""]:
            self.assertEqual(da.main(["--seconds", bad]), 2, bad)

    def test_wav_is_one_second(self):
        path = os.path.join(self.tmp, "b.wav")
        da.make_wav(path)
        with wave.open(path) as w:
            self.assertEqual(w.getnframes(), da.RATE)


def find_powershell():
    return shutil.which("pwsh") or shutil.which("powershell") or shutil.which("powershell.exe")


class SoundTests(Base):
    def setUp(self):
        super().setUp()
        self.media = os.path.join(self.tmp, "Media")
        os.makedirs(self.media)
        for f in ("Alarm01.wav", "chimes.WAV", "notes.txt", "beep.wav", "tada.wav"):
            open(os.path.join(self.media, f), "w").close()
        for name, value in (("sound_dir", lambda: self.media), ("sound_exts", lambda: (".wav",))):
            self.addCleanup(setattr, da, name, getattr(da, name))
            setattr(da, name, value)

    def test_system_sounds_lists_playable_files_by_name(self):
        sounds = da.system_sounds()
        # "beep" is the built-in one, so a system file of that name is not offered
        self.assertEqual(list(sounds), ["Alarm01", "chimes", "tada"])
        self.assertEqual(sounds["chimes"], os.path.join(self.media, "chimes.WAV"))

    def test_missing_folder_means_no_system_sounds(self):
        da.sound_dir = lambda: os.path.join(self.tmp, "nowhere")
        self.assertEqual(da.system_sounds(), {})

    def test_default_sound_is_the_beep(self):
        self.assertEqual(da.load_sound(), "beep")
        os.makedirs(os.path.dirname(da.CONFIG))
        with open(da.CONFIG, "w") as fh:
            json.dump({"sound": 7}, fh)
        self.assertEqual(da.load_sound(), "beep")

    def test_saving_one_setting_keeps_the_other(self):
        self.assertEqual(da.main(["--set-sound", "chimes"]), 0)
        self.assertEqual(da.main(["--set-seconds", "9"]), 0)
        self.assertEqual((da.load_sound(), da.load_seconds()), ("chimes", 9))
        self.assertEqual(da.main(["--set-sound=tada"]), 0)
        self.assertEqual((da.load_sound(), da.load_seconds()), ("tada", 9))

    def test_unknown_sound_is_refused(self):
        self.assertEqual(da.main(["--set-sound", "nope"]), 2)
        self.assertEqual(da.main(["--sound", "nope"]), 2)
        self.assertFalse(os.path.exists(da.CONFIG))

    def test_list_sounds_marks_the_saved_one(self):
        da.save_setting("sound", "chimes")
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            self.assertEqual(da.main(["--list-sounds"]), 0)
        self.assertEqual(out.getvalue().splitlines(), ["  beep", "  Alarm01", "* chimes", "  tada"])


class DetachTests(Base):
    """detach() is replaced by Capture elsewhere; these call the real one with Popen faked."""

    DETACHED_PROCESS, CREATE_NO_WINDOW, BREAKAWAY = 0x00000008, 0x08000000, 0x01000000

    def run_detach(self, os_name, refuse_breakaway=False):
        calls = []

        def fake_popen(cmd, **kw):
            calls.append(kw)
            if refuse_breakaway and kw.get("creationflags", 0) & self.BREAKAWAY:
                raise PermissionError("job forbids breakaway")

        with mock.patch.object(da.os, "name", os_name), mock.patch.object(da.subprocess, "Popen", fake_popen):
            self._detach(["powershell.exe"])
        return calls

    def test_windows_never_uses_detached_process(self):
        # with no console at all, native powershell.exe exits before running the script
        flags = self.run_detach("nt")[-1]["creationflags"]
        self.assertFalse(flags & self.DETACHED_PROCESS)
        self.assertTrue(flags & self.CREATE_NO_WINDOW)
        self.assertTrue(flags & self.BREAKAWAY)

    def test_windows_retries_inside_the_job_when_breakaway_is_refused(self):
        calls = self.run_detach("nt", refuse_breakaway=True)
        self.assertEqual(len(calls), 2)
        self.assertFalse(calls[1]["creationflags"] & (self.BREAKAWAY | self.DETACHED_PROCESS))
        self.assertTrue(calls[1]["creationflags"] & self.CREATE_NO_WINDOW)

    def test_wsl_and_posix_start_a_new_session(self):
        calls = self.run_detach("posix")
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["start_new_session"])
        self.assertNotIn("creationflags", calls[0])


class WindowsScriptTests(Base):
    def script(self, msg="hello", seconds=5, saved=5):
        da.ring_windows("C:\\tmp\\beep.wav", msg, "C:\\tmp\\config.json", seconds, saved,
                        "Alarm01", "C:\\Windows\\Media", "chimes")
        return base64.b64decode(self.capture.cmd[-1]).decode("utf-16-le")

    def test_all_placeholders_filled(self):
        self.assertNotRegex(self.script(), r"__[A-Z]+__")

    def test_user_text_never_in_source(self):
        ps = self.script(msg=NASTY)
        for piece in ("PWNED", "calc", LQ, "R&D"):
            self.assertNotIn(piece, ps)

    def test_sound_names_arrive_base64_encoded(self):
        ps = self.script()
        for name in ("Alarm01", "chimes", "C:\\Windows\\Media"):
            self.assertNotIn(name, ps)
            self.assertIn(base64.b64encode(name.encode()).decode(), ps)

    def test_command_line_fits_the_longest_message(self):
        # CreateProcess takes at most 32767 characters, and the script grows with every feature
        da.ring_windows("C:\\x\\beep.wav", "\U0001F600" * da.MAX_MESSAGE, "C:\\x\\config.json", 5, 5,
                        "Windows Notify System Generic", "C:\\Windows\\Media", "Windows Notify Calendar")
        self.assertLess(sum(len(part) + 3 for part in self.capture.cmd), 32767)

    def test_zero_means_ring_limit(self):
        self.assertIn("$ring.Interval = %d * 1000" % da.RING_LIMIT, self.script(seconds=0))

    @unittest.skipUnless(find_powershell(), "no PowerShell")
    def test_script_parses(self):
        path = os.path.join(self.tmp, "alarm.ps1")
        with open(path, "w", encoding="utf-8-sig") as fh:
            fh.write(self.script(msg=NASTY))
        check = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                 "$env:PSFILE, [ref]$null, [ref]$e); $e | ForEach-Object { $_.Message }; exit $e.Count")
        r = subprocess.run([find_powershell(), "-NoProfile", "-Command", check],
                           env=dict(os.environ, PSFILE=path), capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


@unittest.skipIf(os.name == "nt", "bash script runs on macOS and Linux")
class PosixScriptTests(Base):
    """Runs the real bash script (with /bin/bash, so bash 3.2 on macOS) against fakes."""

    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.log = os.path.join(self.tmp, "ticks.log")
        self.fake("fakeplay", 'echo tick >> "$TICKS"; sleep 0.2')
        self.workdir = os.path.join(self.tmp, "work")
        os.makedirs(self.workdir)
        self._which = da.shutil.which
        self.addCleanup(setattr, da.shutil, "which", self._which)

    def fake(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)

    def only(self, *names):
        da.shutil.which = lambda p: os.path.join(self.bin, p) if p in names else None

    def run_captured(self, **extra_env):
        cmd = self.capture.cmd
        cmd[4] = os.path.join(self.bin, "fakeplay")
        env = dict(self.capture.env, PATH=self.bin + os.pathsep + os.environ["PATH"],
                   TICKS=self.log, **extra_env)
        start = time.time()
        r = subprocess.run(cmd, env=env, cwd=self.workdir, timeout=30, stderr=subprocess.PIPE, text=True)
        self.stderr = r.stderr  # shown when an assertion fails
        return time.time() - start

    def ticks(self):
        try:
            with open(self.log) as fh:
                return len(fh.read().split())
        except OSError:
            return 0

    def test_sound_stops_after_ring_time_while_popup_stays(self):
        self.fake("zenity", "sleep 3")
        self.only("zenity")
        da.ring_linux("/x.wav", "m", 1, 5)
        took = self.run_captured()
        self.assertGreaterEqual(took, 2.5)                       # popup kept it alive
        self.assertTrue(2 <= self.ticks() <= 8, (self.ticks(), self.stderr))  # sound ran about 1 s
        before = self.ticks()
        time.sleep(0.6)
        self.assertEqual(self.ticks(), before)                   # nothing left playing

    def test_closing_popup_stops_sound(self):
        self.fake("zenity", "sleep 0.5")
        self.only("zenity")
        da.ring_linux("/x.wav", "m", 30, 5)
        self.assertLess(self.run_captured(), 5)
        before = self.ticks()
        time.sleep(0.6)
        self.assertEqual(self.ticks(), before)

    def test_failed_popup_keeps_the_sound(self):
        self.fake("zenity", "exit 255")  # e.g. no display
        self.only("zenity")
        da.ring_linux("/x.wav", "m", 1, 5)
        self.run_captured()
        self.assertGreaterEqual(self.ticks(), 3, self.stderr)

    def test_linux_picker_input(self):
        self.fake("zenity", 'case "$*" in *--scale*) printf "%s" "$PICK" ;; *) echo "$DA_SETTINGS"; exit 1 ;; esac')
        self.only("zenity")
        cases = {"08": 8, " 12 ": 12, "0": 0, "1.5": None, "abc": None, "99": None}
        for pick, expected in cases.items():
            if os.path.exists(da.CONFIG):
                os.remove(da.CONFIG)
            da.ring_linux("/x.wav", "m", 1, 5)
            self.run_captured(PICK=pick)
            saved = da.load_seconds() if os.path.exists(da.CONFIG) else None
            self.assertEqual(saved, expected, repr(pick))

    def test_picker_keeps_the_saved_sound(self):
        self.fake("zenity", 'case "$*" in *--scale*) printf "%s" "$PICK" ;; *) echo "$DA_SETTINGS"; exit 1 ;; esac')
        self.only("zenity")
        da.save_setting("sound", "chimes")
        da.ring_linux("/x.wav", "m", 1, 5)
        self.run_captured(PICK="8")
        self.assertEqual(da.load_config(), {"sound": "chimes", "ring_seconds": 8})

    def test_macos_flow_with_fakes(self):
        self.fake("osascript",
                  'case "$*" in *"display dialog"*) printf "%s" "$PICK" ;; '
                  '*) echo "button returned:$DA_SETTINGS" ;; esac')
        da.ring_macos("/x.wav", "m", 1, 5)
        self.run_captured(PICK="09")
        self.assertEqual(da.load_seconds(), 9)

    def test_no_shell_injection(self):
        out = os.path.join(self.tmp, "args.txt")
        self.fake("zenity", 'printf "%s\\n" "$@" > "$ARGS_OUT"')
        self.only("zenity")
        da.ring_linux("/x.wav", NASTY, 1, 5)
        self.run_captured(ARGS_OUT=out)
        for name in ("PWNED", "PWNED2", "PWNED3"):
            self.assertFalse(os.path.exists(os.path.join(self.workdir, name)), name)
        with open(out) as fh:
            self.assertIn(NASTY, fh.read())  # arrived as plain text

    @unittest.skipUnless(shutil.which("osacompile"), "macOS only")
    def test_applescript_compiles(self):
        for lines in (da.MAC_ALERT, da.MAC_PICKER):
            args = ["osacompile", "-o", os.path.join(self.tmp, "check.scpt")]
            for line in lines:
                args += ["-e", line]
            r = subprocess.run(args, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + "\n" + "\n".join(lines))

    def test_osascript_command_keeps_lines_intact(self):
        words = shlex.split(da.osascript(da.MAC_ALERT, '"$1"'))
        self.assertEqual([words[i + 1] for i, w in enumerate(words) if w == "-e"], da.MAC_ALERT)

if __name__ == "__main__":
    unittest.main()
