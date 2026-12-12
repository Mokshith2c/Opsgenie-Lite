# OpsGenie-Lite

OpsGenie-Lite is a small incident-triage app for monitoring server health, grouping related alerts, investigating likely causes, and recording operator-approved **simulated** actions. It supports live telemetry from monitoring agents, but it never runs commands or changes real machines.

## What it does

- Collects CPU, memory, disk, network, and optional hardware metrics from monitoring agents and the built-in five-node simulator.
- Creates deduplicated threshold and rolling-baseline alerts, including sustained network-rate spikes.
- Correlates related alerts by rack and service dependency.
- Runs one central investigation workflow: it selects relevant read-only tools, compares similar synthetic incidents, checks runbooks, and presents evidence, confidence, and a possible cause.
- Uses the configured Groq model for tool selection and structured analysis when available. Model output must cite returned tool evidence; otherwise the app uses a clearly labelled, deterministic fallback.
- Requires operator approval before applying any simulated action. Simulated actions change only simulator state. Real-machine control, shell commands, notifications, and ticket creation are disabled.
- Presents the operator workflow through Dashboard, Monitoring / Simulator, Alerts, Incidents, and AI Investigation.

Historical incidents and runbooks are synthetic examples, not production incident data. The optional forecasting, research, and ML evaluation APIs remain available for experiments but are not part of the primary operator workflow.

## Setup (Windows PowerShell)

```powershell
cd OpsGenie-Lite
copy .env.example .env          # edit DASHBOARD_API_KEY and AGENT_ENROLLMENT_KEY
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
```

Run the backend:

```powershell
uvicorn backend.main:app --reload
```

The API documentation is available at `http://127.0.0.1:8000/docs`. In development, the backend can fall back to in-memory storage if MongoDB is unavailable.

Run the frontend:

```powershell
cd frontend
copy .env.local.example .env.local   # set NEXT_PUBLIC_DASHBOARD_API_KEY to match DASHBOARD_API_KEY
npm install
npm run dev                          # http://localhost:3000
```

## Verify or demonstrate

```powershell
python -m pytest backend\tests -q
python -m scripts.demo_e2e
python -m scripts.demo_triage [cooling_failure|fan_failure|disk_failing|cascading_db_slowdown]
```

To try the application, open **Monitoring / Simulator**, start the simulator or inject a guided fault, then review Alerts and run an investigation. The investigation page shows the timeline, tools and evidence used, uncertainty, related history, and simulated action history. Confirm an action in the UI to apply it to the simulator.

Set `GROQ_API_KEY` to enable LLM tool selection and structured analysis. Without it, the deterministic fallback remains available and is identified in each investigation.

## Monitoring agents and documentation

- [Windows monitoring agent](monitoring-agents/windows-agent/README.md)
- [Ubuntu monitoring agent](monitoring-agents/ubuntu-agent/README.md)
- [Demo guide](documentation/DEMO_GUIDE.md)
- [Technical report](documentation/TECHNICAL_REPORT.md)
- [VirtualBox networking guide](documentation/virtualbox-networking.md)
