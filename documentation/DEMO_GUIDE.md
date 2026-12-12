# OpsGenie-Lite Demo Guide

## 1. Run the end-to-end demo

From the project root:

```powershell
python -m scripts.demo_e2e
```

The script uses in-memory storage, enrolls sample machines, generates telemetry, injects a simulated issue, runs the single-investigator workflow, and checks that real-machine actions remain blocked.

## 2. Run the application

1. Start the backend with `uvicorn backend.main:app --reload`.
2. In `frontend/`, run `npm install` once and then `npm run dev`.
3. Open `http://localhost:3000`.

The default test lab has five virtual servers. Use **Monitoring / Simulator** to start auto-run, generate readings, or inject a guided fault. Then:

1. Review the alerts and their rack/dependency grouping.
2. Open **AI Investigation** and select a server to investigate.
3. Review the timeline, read-only tool calls, evidence, uncertainty, runbook, and similar historical cases.
4. Review the recommended action and confirm it to apply the modeled effect to simulator state.

No action sends a notification, creates a ticket, runs a shell command, or controls a real machine. Every state-changing simulated action requires operator confirmation.

## 3. Optional live telemetry and LLM

The Windows and Ubuntu monitoring agents can send real telemetry to the backend. The app can analyze that telemetry but all real-machine actions remain blocked.

Set `GROQ_API_KEY` to let a Groq model select investigation tools and return a structured, evidence-referenced hypothesis. Without a configured or available model, the app uses a clearly labelled deterministic fallback. Model output cannot call tools outside the read-only allowlist.

## 4. Guided scenarios

The simulator supports cooling, fan, disk, CPU, memory, network, and cascading database faults. Try the programmatic demo for a specific scenario:

```powershell
python -m scripts.demo_triage
python -m scripts.demo_triage fan_failure
python -m scripts.demo_triage disk_failing
python -m scripts.demo_triage cascading_db_slowdown
```

The optional synthetic ML evaluation can still be run with `python -m scripts.run_evaluation`; it is an offline experiment and is not used to control the live investigation workflow.
