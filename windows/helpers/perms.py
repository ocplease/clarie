"""perms (Windows): the permission status the onboarding screen shows. Port of src/perms.swift.
  perms status                       -> {"mic": "granted"|"denied", "screen": "granted", "speech": "granted", "speech_needed": false}
  perms request mic|screen|speech    -> desktop apps get no permission prompt on Windows: prints the status line
  perms open mic|screen|speech       -> mic opens Settings > Privacy > Microphone; screen and speech need nothing
Screen capture needs no permission on Windows and speech runs locally (faster-whisper), so only the microphone can be "denied":
when microphone access is off for the device (HKLM) or the user (HKCU), or "Let desktop apps access your microphone" is off."""
import json, os, sys, winreg

KEY = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"


def denied(root, sub):
    try:
        with winreg.OpenKey(root, sub) as k: return str(winreg.QueryValueEx(k, "Value")[0]).lower() == "deny"
    except OSError: return False            # no value = never changed = allowed


def mic_state():
    off = denied(winreg.HKEY_LOCAL_MACHINE, KEY) or denied(winreg.HKEY_CURRENT_USER, KEY) or denied(winreg.HKEY_CURRENT_USER, KEY + r"\NonPackaged")
    return "denied" if off else "granted"


def main():
    args = sys.argv[1:] + ["", ""]
    if args[0] == "open" and args[1] == "mic":
        try: os.startfile("ms-settings:privacy-microphone")
        except OSError: pass
    print(json.dumps({"mic": mic_state(), "screen": "granted", "speech": "granted", "speech_needed": False}), flush=True)


if __name__ == "__main__":
    main()
