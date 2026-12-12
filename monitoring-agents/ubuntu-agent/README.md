# OpsGenie-Lite Ubuntu Monitoring Agent

Collects aggregate CPU, RAM, disk, network rates, `load_avg_1m`, uptime, and locally redacted top-process lists using `psutil` and posts them to the OpsGenie-Lite backend.

## Privacy & Local Redaction
- Strips paths from process names (`/home/bob/bin/worker` -> `worker`).
- Never collects command lines, environment variables, usernames, working directories, or remote socket IPs.
- Masks any accidental email, IPv4, home path, or token substring before sending.
- Reports `temperature_c = null` ("Sensor unavailable") inside VMs where no hardware thermal sensor is exposed.

## Quick Start (Ubuntu VM)
See [virtualbox-networking.md](../../documentation/virtualbox-networking.md) first so the Ubuntu VM can reach the Windows-hosted backend.

```bash
cd ubuntu-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export ENROLLMENT_KEY="<your AGENT_ENROLLMENT_KEY>"
python3 agent.py \
  --url http://192.168.56.1:8000 \
  --host-machine-id "<windows_machine_id>" \
  --interval 5
```

Credentials are saved to `~/.opsgenie_ubuntu_agent.json` with `0600` permissions.
