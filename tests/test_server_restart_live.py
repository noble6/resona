"""Resona recovers by itself when the sound server restarts ("Restart audio", crash, update).

Runs only inside tests/run_pipewire.sh: it kills and restarts that private server.
"""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

if os.environ.get("RESONA_PRIVATE_PIPEWIRE") != "1" or not os.environ.get("RESONA_TEST_SERVER_PIDS"):
    sys.exit("refusing to run outside tests/run_pipewire.sh (it restarts the sound server)")

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path(os.environ["RESONA_TEST_RUNTIME"])
# the harness environment, untouched: restarted daemons must keep its config, which turns off
# ALSA/Bluetooth discovery so they never open the machine's real sound cards
SERVER_ENV = dict(os.environ)
CFG = Path(tempfile.mkdtemp(dir=RUNTIME))
os.environ["XDG_CONFIG_HOME"] = str(CFG)
os.environ.setdefault("RESONA_PLUGIN", str(ROOT / "engine/resona.so"))
os.environ["RESONA_SHM"] = str(RUNTIME / "restart.shm")
os.environ["RESONA_MIC_SHM"] = str(RUNTIME / "restart-mic.shm")
os.environ.pop("RESONA_TEST_TARGET", None)
sys.path.insert(0, str(ROOT / "app"))

from PySide6.QtCore import QCoreApplication, QEventLoop, QProcess, QTimer  # noqa: E402

fails = 0


def check(ok, msg):
    global fails
    print(("  ok   " if ok else "  FAIL ") + msg, flush=True)
    fails += 0 if ok else 1


def pactl(*args):
    try:
        return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5).stdout.strip()
    except subprocess.TimeoutExpired:
        return ""


def pump(seconds):
    loop = QEventLoop()
    QTimer.singleShot(int(seconds * 1000), loop.quit)
    loop.exec()


def wait_until(cond, seconds=12):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        pump(0.2)
    return cond()


def fake_devices():
    pactl("load-module", "module-null-sink", "sink_name=ci_rs_hw")
    pactl("load-module", "module-null-sink", "sink_name=ci_rs_mic_feed", "channel_map=mono")
    pactl("load-module", "module-remap-source", "master=ci_rs_mic_feed.monitor", "source_name=ci_rs_mic",
          "channels=1", "channel_map=mono")
    ok = wait_until(lambda: "ci_rs_hw" in pactl("list", "short", "sinks")
                    and "ci_rs_mic\t" in pactl("list", "short", "sources") + "\t", 8)
    pactl("set-default-sink", "ci_rs_hw")
    pactl("set-default-source", "ci_rs_mic")
    return ok


def restart_server():
    """Kill this private server's daemons and start fresh ones, like `systemctl restart pipewire`."""
    pids = [int(p) for p in os.environ["RESONA_TEST_SERVER_PIDS"].split()]
    extra = RUNTIME / "extra-pids"
    if extra.exists():
        pids += [int(p) for p in extra.read_text().split()]
    for pid in pids:
        try:
            os.kill(pid, 15)
        except ProcessLookupError:
            pass
    pump(1.0)
    logs = [open(RUNTIME / f"restart-{n}.log", "w") for n in ("pipewire", "pulse", "wireplumber")]
    new = [subprocess.Popen(["pipewire"], stdout=logs[0], stderr=subprocess.STDOUT, env=SERVER_ENV)]
    wait_until(lambda: (RUNTIME / "pipewire-0").exists(), 10)
    new.append(subprocess.Popen(["pipewire-pulse"], stdout=logs[1], stderr=subprocess.STDOUT, env=SERVER_ENV))
    new.append(subprocess.Popen(["wireplumber"], stdout=logs[2], stderr=subprocess.STDOUT, env=SERVER_ENV))
    extra.write_text(" ".join(str(p.pid) for p in new))
    return wait_until(lambda: subprocess.run(["pactl", "info"], capture_output=True).returncode == 0, 10)


def main():
    app = QCoreApplication.instance() or QCoreApplication([])  # noqa: F841
    from resona import persistence
    from resona.backend import Backend

    check(fake_devices(), "fake speakers and microphone created")
    persistence.save_state({"output": "ci_rs_hw", "follow": True, "capture_all": False, "app_auto": False,
                            "update_freq": "manual", "mic": {"on": True, "default": True}})
    backend = Backend()
    try:
        check(wait_until(lambda: backend.running and pactl("get-default-sink") == "resona_sink", 15),
              "Resona starts and owns the default output")
        check(wait_until(lambda: pactl("get-default-source") == "resona_mic", 15),
              "Resona Microphone starts and is the default input")

        check(restart_server(), "sound server restarted underneath Resona")
        # Real sound cards take a moment to come back, and PipeWire offers only its "Dummy
        # Output" (auto_null) meanwhile. Resona must not latch onto it (seen on slow CI runners).
        pump(3.0)
        check(fake_devices(), "hardware came back after the restart")
        real = [line for line in pactl("list", "short", "sinks").splitlines() if "alsa_" in line or "bluez" in line]
        check(not real, "the restarted private server never touches real sound cards")

        check(wait_until(lambda: backend._sub.state() == QProcess.ProcessState.Running, 10),
              "Resona listens for audio events again")
        check(wait_until(lambda: "resona_sink" in pactl("list", "short", "sinks")
                         and pactl("get-default-sink") == "resona_sink", 20),
              f"Resona Sound is back and the default output again ({pactl('get-default-sink')})")
        check(wait_until(lambda: "resona_mic\t" in pactl("list", "short", "sources") + "\t"
                         and pactl("get-default-source") == "resona_mic", 20),
              f"Resona Microphone is rebuilt and the default input again ({pactl('get-default-source')})")

        # and it really is listening: a user's output choice is followed again
        pactl("load-module", "module-null-sink", "sink_name=ci_rs_other")
        wait_until(lambda: "ci_rs_other" in pactl("list", "short", "sinks"), 5)
        pactl("set-default-sink", "ci_rs_other")
        check(wait_until(lambda: backend.output == "ci_rs_other" and pactl("get-default-sink") == "resona_sink", 15),
              f"events flow again: picking another output is followed (now {backend.output})")
    finally:
        if fails:
            print(f"  diag: status={backend.status!r} running={backend.running} busy={backend.busy} "
                  f"target={backend.pipe.target} output={backend.output} sub={backend._sub.state()} "
                  f"follow={backend.follow}", flush=True)
            print("  diag sinks:", pactl("list", "short", "sinks").replace("\n", " | "), flush=True)
            print("  diag default:", pactl("get-default-sink"), "/", pactl("get-default-source"), flush=True)
        backend.shutdown()
    print("ALL PASSED" if not fails else f"FAILED ({fails})", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
