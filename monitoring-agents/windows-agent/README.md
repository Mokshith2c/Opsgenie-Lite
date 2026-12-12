# OpsGenie-Lite Windows Monitoring Agent

Collects aggregate CPU, RAM, disk, network rates, uptime, and locally redacted top-process lists using `psutil` and posts them to the OpsGenie-Lite backend.

## Privacy & Local Redaction
- Strips directory paths from process names (`C:\Users\alice\app.exe` -> `app.exe`).
- Never collects command lines, environment variables, usernames, working directories, or remote socket IPs.
- Masks any accidental email, IPv4, home path, or token substring before sending.
- Reports `temperature_c = null` ("Sensor unavailable") when Windows does not expose thermal sensors.

## Quick Start (PowerShell)
```powershell
cd monitoring-agents\windows-agent
pip install -r requirements.txt
$env:ENROLLMENT_KEY = "<your AGENT_ENROLLMENT_KEY from .env>"
python agent.py --url http://127.0.0.1:8000 --interval 5
```

After first registration, your `machine_id` and bearer token are saved to `%USERPROFILE%\.opsgenie_windows_agent.json`.
If you are also running an Ubuntu VM in VirtualBox on this Windows machine, note the printed `machine_id` and pass it as `--host-machine-id` to the Ubuntu agent!
