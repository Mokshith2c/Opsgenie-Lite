"use client";
import { useEffect, useState } from "react";
import ExpandableSection from "../../components/ExpandableSection";
import FeedbackBanner from "../../components/FeedbackBanner";
import { InfoIcon, RefreshIcon } from "../../components/Icons";
import InfoTooltip from "../../components/InfoTooltip";
import { useToast } from "../../components/ToastProvider";
import { formatScenarioName } from "../../lib/humanize";
import { EvaluationReport, getEvaluation } from "../../services/api";

export default function ResearchPage() {
  const { pushToast } = useToast();
  const [report, setReport] = useState<EvaluationReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = async (refresh = false) => {
    setLoading(true);
    try {
      const r = await getEvaluation(refresh);
      setReport(r);
      setError(null);
      if (refresh) {
        pushToast({
          tone: "success",
          title: "Reliability check updated",
          message: `Evaluated ${r.total_evaluated_samples} test readings across ${r.per_scenario.length} scenarios.`,
        });
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      if (refresh) {
        pushToast({ tone: "error", title: "Evaluation failed", message: msg });
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-4 sm:p-8">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Detection Reliability</h1>
          <p className="prose-measure mt-1 text-sm text-slate-600">
            How accurately the system catches real issues and avoids false alarms, measured on isolated simulated test episodes.
          </p>
        </div>
        <button
          type="button"
          onClick={() => load(true)}
          disabled={loading}
          className="inline-flex items-center gap-2 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
        >
          <RefreshIcon className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          <span>{loading ? "Checking reliability…" : "Re-run Check"}</span>
        </button>
      </div>

      {error && <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />}

      {loading && !report && (
        <div className="space-y-4">
          <div className="h-24 animate-pulse rounded-lg border border-slate-200 bg-white" />
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-28 animate-pulse rounded-lg border border-slate-200 bg-white" />
            ))}
          </div>
        </div>
      )}

      {report && (
        <>
          <div className="flex items-start gap-3 rounded-lg border border-amber-200 bg-amber-50/70 p-4 text-xs text-amber-950">
            <InfoIcon className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
            <div className="prose-measure">
              <p className="font-semibold">How this check works (Simulated Test Data)</p>
              <p className="mt-1 leading-relaxed">{report.evaluation_protocol}</p>
              {report.limitations.length > 0 && (
                <ul className="mt-2 list-disc space-y-1 pl-4 text-amber-900">
                  {report.limitations.map((l, i) => (
                    <li key={i}>{l}</li>
                  ))}
                </ul>
              )}
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-slate-200 bg-white p-5">
              <div className="flex items-center gap-1">
                <p className="text-xs font-medium text-slate-500">Alert Accuracy</p>
                <InfoTooltip
                  label="Alert Accuracy (Precision)"
                  explanation="Percentage of raised alerts that corresponded to an actual simulated fault."
                />
              </div>
              <p className="mt-2 text-2xl font-semibold text-blue-700">
                {(report.anomaly_detection.precision * 100).toFixed(1)}%
              </p>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                How often a flagged problem turns out to be a real issue.
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-5">
              <div className="flex items-center gap-1">
                <p className="text-xs font-medium text-slate-500">Issues Caught</p>
                <InfoTooltip
                  label="Issues Caught (Recall)"
                  explanation="Percentage of real fault samples detected by the system."
                />
              </div>
              <p className="mt-2 text-2xl font-semibold text-emerald-700">
                {(report.anomaly_detection.recall * 100).toFixed(1)}%
              </p>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                Share of real problems caught during testing.
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-5">
              <div className="flex items-center gap-1">
                <p className="text-xs font-medium text-slate-500">False Alarm Rate</p>
                <InfoTooltip
                  label="False Alarm Rate"
                  explanation="How often healthy behavior triggers a warning before confirmation rules filter out transient spikes."
                />
              </div>
              <p className="mt-2 text-2xl font-semibold text-amber-800">
                {(report.anomaly_detection.false_positive_rate * 100).toFixed(1)}%
              </p>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                {report.alerting_with_confirmation
                  ? `Drops to ${(report.alerting_with_confirmation.false_positive_rate * 100).toFixed(1)}% with 2-check confirmation.`
                  : "How often normal behavior triggers an alert."}
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-5">
              <p className="text-xs font-medium text-slate-500">Forecast Margin of Error</p>
              <p className="mt-2 text-2xl font-semibold text-slate-900">
                ±{report.forecasting.cpu_mae ?? "—"}% / ±{report.forecasting.ram_mae ?? "—"}%
              </p>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                Average CPU / Memory forecast difference from actual usage.
              </p>
            </div>
          </div>

          {report.detector_comparison && (
            <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">Detector Comparison (Same Test Set)</h2>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Fair comparison of static thresholds, the live detector ({report.live_detector ?? "thresholds+rolling_baseline"}), and offline Isolation Forest.
                  </p>
                </div>
              </div>
              <div className="mt-4 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-200 text-slate-600">
                    <tr>
                      <th className="py-2.5 pr-4 font-medium">Detector</th>
                      <th className="py-2.5 pr-4 font-medium">Precision</th>
                      <th className="py-2.5 pr-4 font-medium">Recall</th>
                      <th className="py-2.5 pr-4 font-medium">F1</th>
                      <th className="py-2.5 pr-4 font-medium">ROC-AUC</th>
                      <th className="py-2.5 font-medium">Mean Latency</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {Object.entries(report.detector_comparison).map(([key, det]) => (
                      <tr key={key}>
                        <td className="py-3 pr-4 font-medium text-slate-900">
                          {key.replace(/_/g, " ")}
                          {det.is_live_detector && (
                            <span className="ml-2 rounded bg-emerald-50 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-800">
                              LIVE
                            </span>
                          )}
                        </td>
                        <td className="py-3 pr-4">{det.applicable && det.precision != null ? `${(det.precision * 100).toFixed(1)}%` : "N/A"}</td>
                        <td className="py-3 pr-4">{det.applicable && det.recall != null ? `${(det.recall * 100).toFixed(1)}%` : "N/A"}</td>
                        <td className="py-3 pr-4">{det.applicable && det.f1 != null ? `${(det.f1 * 100).toFixed(1)}%` : "N/A"}</td>
                        <td className="py-3 pr-4">{det.applicable && det.roc_auc != null ? det.roc_auc.toFixed(3) : "N/A"}</td>
                        <td className="py-3 text-slate-600">
                          {det.applicable && det.inference_latency_ms ? `${det.inference_latency_ms.mean_ms.toFixed(3)} ms` : det.reason ?? "N/A"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          )}

          <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
            <h2 className="text-base font-semibold text-slate-900">Results by Failure Scenario</h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Performance across {report.total_evaluated_samples} test readings in different simulated incidents.
            </p>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 text-slate-600">
                  <tr>
                    <th className="py-2.5 pr-4 font-medium">Scenario</th>
                    <th className="py-2.5 pr-4 font-medium">Alert Accuracy</th>
                    <th className="py-2.5 pr-4 font-medium">Issues Caught</th>
                    <th className="py-2.5 pr-4 font-medium">False Alarms</th>
                    <th className="py-2.5 font-medium">Test Readings</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {report.per_scenario.map((s) => (
                    <tr key={s.episode_id}>
                      <td className="py-3 pr-4 font-medium text-slate-900">
                        {formatScenarioName(s.episode_id)}
                      </td>
                      <td className="py-3 pr-4">{(s.precision * 100).toFixed(1)}%</td>
                      <td className="py-3 pr-4">{(s.recall * 100).toFixed(1)}%</td>
                      <td className="py-3 pr-4">{(s.fpr * 100).toFixed(1)}%</td>
                      <td className="py-3 text-slate-600">
                        {s.evaluated_samples} ({s.positives} with issue)
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <ExpandableSection
            title="Technical ML Metrics"
            subtitle="F1 score, ROC-AUC, detection lead time, and confusion matrix"
          >
            <div className="space-y-4 text-xs">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                  <p className="text-slate-500">F1 Score</p>
                  <p className="mt-1 text-base font-semibold text-slate-900">
                    {(report.anomaly_detection.f1 * 100).toFixed(1)}%
                  </p>
                </div>
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                  <p className="text-slate-500">ROC-AUC</p>
                  <p className="mt-1 text-base font-semibold text-slate-900">
                    {report.anomaly_detection.roc_auc !== null ? report.anomaly_detection.roc_auc.toFixed(3) : "N/A"}
                  </p>
                </div>
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                  <p className="text-slate-500">Mean Detection Lead</p>
                  <p className="mt-1 text-base font-semibold text-slate-900">
                    {report.anomaly_detection.mean_detection_lead_steps} steps
                  </p>
                </div>
                <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                  <p className="text-slate-500">Confusion Matrix (TP/FP/TN/FN)</p>
                  <p className="mt-1 font-mono font-semibold text-slate-900">
                    {report.anomaly_detection.confusion_matrix.tp} / {report.anomaly_detection.confusion_matrix.fp} /{" "}
                    {report.anomaly_detection.confusion_matrix.tn} / {report.anomaly_detection.confusion_matrix.fn}
                  </p>
                </div>
              </div>

              {report.alerting_with_confirmation && (
                <p className="rounded-md bg-slate-50 p-3 leading-relaxed text-slate-700">
                  <strong>With 2-sample alert confirmation ({report.alerting_with_confirmation.rule}):</strong>{" "}
                  Precision {(report.alerting_with_confirmation.precision * 100).toFixed(1)}%, Recall{" "}
                  {(report.alerting_with_confirmation.recall * 100).toFixed(1)}%, F1{" "}
                  {(report.alerting_with_confirmation.f1 * 100).toFixed(1)}%, False Positive Rate{" "}
                  {(report.alerting_with_confirmation.false_positive_rate * 100).toFixed(1)}%.
                </p>
              )}
            </div>
          </ExpandableSection>
        </>
      )}
    </main>
  );
}
