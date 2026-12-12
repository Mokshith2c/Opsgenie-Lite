# Modernization Plan: Incident Triage Operator Workflow

**Project**: OpenAIDataCenter

---

## Technical Framework

- **Languages**: Python (FastAPI backend); TypeScript (Next.js frontend)
- **Frameworks**: FastAPI; Next.js App Router with React
- **Build and test**: pytest; npm build
- **Data**: MongoDB with the existing in-memory fallback; synthetic incident history and simulator data
- **Key dependencies**: LangGraph/LangChain, Groq integration, NumPy/scikit-learn, Recharts

The supplied baseline is 44 passing backend tests, a working end-to-end demo, and a successful frontend build. The build currently reports a Next.js/React deprecation warning. Resolving that warning through a framework/package upgrade is not part of this plan.

## Overview

Improve the existing datacenter incident-triage application without expanding it into a production operations platform. Preserve and improve simulated monitoring, alerting, correlation, and synthetic incident history; center investigation on one tool-using LLM agent with a deterministic fallback only when the LLM is unavailable; and make its evidence, uncertainty, recommendations, and simulated approval outcome understandable to operators.

The application will make its simulated data source explicit, remove or disable machine-control and command-execution paths, and present an operator workflow centered on Dashboard, Monitoring/Simulator, Alerts, Incidents, and AI Investigation. Unneeded advanced forecasting/research surfaces, custom ML training, redundant charts/configuration, and multi-agent orchestration will be simplified or retired only after checking references and tests. Relevant documentation and focused regression tests will be updated.

## Scope and Constraints

- Limit changes to the requested incident-triage experience and its supporting backend, frontend, tests, and documentation.
- Keep remediation simulated and require an operator approval decision; persist the incident record and action outcome.
- Never invoke shell/OS commands or perform real machine-control actions. Clearly label simulated data and simulated remediation outcomes.
- The LLM must select investigation tools through actual function/tool calling when available. Use deterministic fallback only when the LLM cannot be used; accurately label fallback results. A successful LLM response with no tool calls is not a reason to run the deterministic planner.
- Ground possible causes in returned evidence and communicate confidence/uncertainty; do not claim a confirmed root cause without sufficient evidence.
- Preserve existing monitoring, simulator, alerting/correlation, and synthetic-history behavior while improving noisy-alert evaluation (baseline false-positive rates supplied: 11.68% overall and 14% for the harmless-noisy scenario).
- Do not read, expose, or overwrite `.env` or other secrets. Reuse existing configuration interfaces without reproducing secret values.
- Do not expand production authentication, upgrade frameworks/dependencies, add cloud infrastructure/deployment, or change unrelated product behavior.
- Avoid destructive removals: first confirm a module or surface is obsolete and has no live references or tests relying on it; otherwise disable or de-emphasize it.
- Do not commit changes.

## Migration Impact Summary

| Application | Current | Intended result | Comments |
|---|---|---|---|
| OpenAIDataCenter | Multi-page triage app | Evidence-led simulated workflow | No cloud deployment |
| Backend | Simulator and multi-agent triage | Single tool-selecting investigator | Preserve deterministic safety |
| Frontend | Dashboard, alerts, simulator, research | Five operator-centered areas | Functional actions and timeline |

## Execution Readiness

**Status**: Ready

**Blocking decisions**:
- None. The user supplied the required behavior, scope, safety boundaries, and acceptance priorities.

Execution is to begin only after the user approves this plan. No target-version, database, deployment, or external-resource decision is required because those changes are outside scope.

## Validation Approach

- Keep the existing backend regression suite passing and add focused tests for LLM tool-call selection, unavailable-LLM fallback labeling, evidence/uncertainty handling, alert correlation, incident history, and approval-only simulated remediation.
- Verify that the application has no reachable real machine-control or command-execution action path.
- Exercise the key operator journeys and controls, verify the familiar-language incident timeline and explicit simulated-source labels, and build the frontend.
- Run the existing synthetic evaluation against its baseline; do not worsen the aggregate false-positive rate and improve the harmless-noisy scenario without regressing alert/correlation coverage.
- Check that docs accurately describe the single-agent/tool-call behavior, fallback, simulation boundary, and removed/de-emphasized features.

## Task Breakdown

See `.metadata/tasks.json` for the executable task definitions, dependencies, and per-task acceptance criteria.
