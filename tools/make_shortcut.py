"""Put a "Buzzer Studio" shortcut on the Desktop.

    python tools/make_shortcut.py

The shortcut starts the app in its own window, with no console.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYTHONW = os.path.join(ROOT, ".venv", "Scripts", "pythonw.exe")
ICON = os.path.join(ROOT, "app", "icon.ico")

SCRIPT = r"""
$desktop = [Environment]::GetFolderPath('Desktop')
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desktop 'Buzzer Studio.lnk'))
$link.TargetPath = $env:BS_TARGET
$link.Arguments = '-m app'
$link.WorkingDirectory = $env:BS_ROOT
$link.IconLocation = $env:BS_ICON
$link.Description = 'Play the ESP32 buzzer board'
$link.Save()
$link.FullName
"""


def main():
    if not os.path.isfile(PYTHONW):
        sys.exit("Run run.bat once first: {} does not exist yet.".format(PYTHONW))
    env = dict(os.environ, BS_TARGET=PYTHONW, BS_ROOT=ROOT, BS_ICON=ICON)
    result = subprocess.run(["powershell", "-NoProfile", "-Command", SCRIPT],
                            env=env, capture_output=True, text=True)
    if result.returncode:
        sys.exit("Could not create the shortcut:\n" + result.stderr)
    print("Shortcut created:", result.stdout.strip())


if __name__ == "__main__":
    main()
