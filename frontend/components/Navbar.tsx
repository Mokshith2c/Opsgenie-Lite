"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useCallback, useState } from "react";
import { humanizeOperatingMode } from "../lib/humanize";
import { getStatus, SystemStatus } from "../services/api";
import { useLiveRefresh, useLiveState } from "./LiveProvider";
import {
  ActivityIcon,
  BellIcon,
  ChartIcon,
  FlaskIcon,
  ServerIcon,
  ShieldIcon,
  StethoscopeIcon,
} from "./Icons";
import InfoTooltip from "./InfoTooltip";

const LINKS = [
  { href: "/", label: "Dashboard", icon: ServerIcon },
  { href: "/alerts", label: "Alerts", icon: BellIcon },
  { href: "/incidents", label: "Incidents", icon: ActivityIcon },
  { href: "/investigation", label: "AI Investigation", icon: StethoscopeIcon },
  { href: "/simulator", label: "Monitoring & Lab", icon: FlaskIcon },
  { href: "/research", label: "Detection Reliability", icon: ChartIcon },
];

export default function Navbar() {
  const pathname = usePathname();
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const wsState = useLiveState();
  const refresh = useCallback(() => {
    getStatus().then(setStatus).catch(() => {});
  }, []);
  useLiveRefresh(refresh, ["alert", "incident", "simulator", "metric"]);

  const modeInfo = status ? humanizeOperatingMode(status.operating_mode) : null;

  return (
    <header className="border-b border-slate-200 bg-white lg:fixed lg:inset-y-0 lg:left-0 lg:z-30 lg:flex lg:w-64 lg:flex-col lg:border-b-0 lg:border-r">
      <div className="flex items-center justify-between px-4 py-3.5 lg:block lg:border-b lg:border-slate-100 lg:px-5 lg:py-5">
        <Link href="/" className="block">
          <span className="text-base font-semibold tracking-tight text-slate-900">OpsGenie-Lite</span>
          <span className="hidden text-xs text-slate-500 lg:mt-1 lg:block">
            Data Center Incident Triage
          </span>
        </Link>
        <div className="flex items-center gap-2 text-xs text-slate-600 lg:hidden">
          <span
            aria-hidden
            className={`h-2 w-2 rounded-full ${
              wsState === "connected" ? "bg-emerald-500" : "bg-amber-400"
            }`}
          />
          <span>{wsState === "connected" ? "Live" : "Syncing"}</span>
        </div>
      </div>

      <nav
        aria-label="Main navigation"
        className="flex gap-1.5 overflow-x-auto px-3 pb-3 lg:flex-1 lg:flex-col lg:gap-1 lg:px-3 lg:py-4"
      >
        {LINKS.map((l) => {
          const Icon = l.icon;
          const active =
            l.href === "/"
              ? pathname === "/" || pathname.startsWith("/machines")
              : pathname === l.href;
          return (
            <Link
              key={l.href}
              href={l.href}
              aria-current={active ? "page" : undefined}
              className={`flex shrink-0 items-center justify-between gap-2 rounded-md px-3 py-2 text-sm transition-colors ${
                active
                  ? "bg-slate-900 font-medium text-white"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
              }`}
            >
              <span className="flex items-center gap-2.5">
                <Icon className={`h-4 w-4 ${active ? "text-white" : "text-slate-400"}`} />
                <span>{l.label}</span>
              </span>

              {l.href === "/alerts" && !!status?.open_alerts && (
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-semibold leading-none ${
                    active ? "bg-red-500 text-white" : "bg-red-100 text-red-700"
                  }`}
                  aria-label={`${status.open_alerts} open alerts`}
                >
                  {status.open_alerts}
                </span>
              )}

              {l.href === "/incidents" && !!status?.open_incidents && (
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-semibold leading-none ${
                    active ? "bg-amber-400 text-slate-950" : "bg-amber-100 text-amber-800"
                  }`}
                  aria-label={`${status.open_incidents} open incidents`}
                >
                  {status.open_incidents}
                </span>
              )}

              {l.href === "/simulator" && status?.simulator_running && (
                <span
                  className={`h-2 w-2 rounded-full ${active ? "bg-emerald-400" : "bg-emerald-500"}`}
                  title="Simulator auto-run active"
                />
              )}
            </Link>
          );
        })}
      </nav>

      <div className="hidden border-t border-slate-100 p-4 text-xs text-slate-600 lg:block">
        <div className="flex items-center gap-2 font-medium text-slate-700">
          <span
            aria-hidden
            className={`h-2 w-2 rounded-full ${
              wsState === "connected" ? "bg-emerald-500" : "bg-amber-400"
            }`}
          />
          <span>
            {wsState === "connected"
              ? "Live updates active"
              : wsState === "connecting"
                ? "Connecting to live stream…"
                : "Reconnecting to server…"}
          </span>
        </div>

        {modeInfo && (
          <div className="mt-3 rounded-md border border-slate-200 bg-slate-50 p-3">
            <div className="flex items-center justify-between gap-1 font-medium text-slate-800">
              <span className="flex items-center gap-1.5">
                <ShieldIcon className="h-3.5 w-3.5 text-slate-500" />
                <span>{modeInfo.title}</span>
              </span>
              <InfoTooltip
                label="Safety Mode"
                explanation="View-only mode prevents any automated changes. Test lab mode allows operator-approved simulated fixes on virtual servers only. Real servers are always protected."
              />
            </div>
            <p className="mt-1.5 leading-relaxed text-slate-500">{modeInfo.description}</p>
          </div>
        )}
      </div>
    </header>
  );
}
