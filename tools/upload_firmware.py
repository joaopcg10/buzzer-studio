"""Copy firmware/synth.py to the board.

    python tools/upload_firmware.py [COM5]

Release the board in Buzzer Studio (or quit it) first: only one program
can use the port.
"""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from app.board import BoardError, _open, find_port


def main():
    port = sys.argv[1] if len(sys.argv) > 1 else find_port()
    if not port:
        sys.exit("No board found.")
    # A running synth confuses the upload tool: stop it first
    try:
        ser = _open(port)
    except BoardError as e:
        sys.exit(str(e))
    ser.write(b"\r\x03\x03\x02")
    time.sleep(0.5)
    ser.close()
    time.sleep(0.3)
    cmd = [sys.executable, "-m", "mpremote", "connect", port,
           "cp", os.path.join(ROOT, "firmware", "synth.py"), ":synth.py"]
    for attempt in range(3):
        if subprocess.run(cmd).returncode == 0:
            print("Uploaded. Press Reconnect in Buzzer Studio.")
            return
        time.sleep(1)
    sys.exit("The upload failed.")


if __name__ == "__main__":
    main()
