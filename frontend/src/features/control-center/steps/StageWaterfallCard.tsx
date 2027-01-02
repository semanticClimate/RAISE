import { GitBranch } from 'lucide-react';
import type React from 'react';
import { useState } from 'react';
import { useControlCenterStore } from '../store/useControlCenterStore';

export const StageWaterfallCard: React.FC = () => {
  const latestStageLedger = useControlCenterStore((s) => s.latestStageLedger);
  const recentStageLedgers = useControlCenterStore((s) => s.recentStageLedgers);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);

  const activeLedger =
    (selectedRunId && recentStageLedgers.find((l) => l.run_id === selectedRunId)) ||
    latestStageLedger;

  const maxStageDuration = activeLedger
    ? Math.max(
        activeLedger.total_duration_ms || 0,
        ...activeLedger.stages.map((st) => st.duration_ms || 0),
        1
      )
    : 1;

  return (
    <div
      className="rounded-xl border border-[#292929] bg-[#0A0A0A] overflow-hidden"
      data-testid="telemetry-stage-waterfall-card"
    >
      <div className="min-h-9 px-3.5 py-2 bg-[#111111] border-b border-[#292929] flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <GitBranch className="w-3.5 h-3.5 text-[#A3A3A3]" aria-hidden="true" />
          <span className="text-xs font-medium text-[#FFFFFF]">
            Pipeline Stage Waterfall (stage_ledger)
          </span>
          {activeLedger && (
            <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-[#171717] text-[#D4D4D4] border border-[#292929]">
              {activeLedger.pipeline_name} · {activeLedger.stage_count || activeLedger.stages.length} nodes ·{' '}
              {Math.round(activeLedger.total_duration_ms)} ms
            </span>
          )}
        </div>

        {recentStageLedgers.length > 1 && (
          <label className="text-[11px] font-mono text-[#A3A3A3] flex items-center gap-1.5">
            <span>Run:</span>
            <select
              value={activeLedger?.run_id || ''}
              onChange={(e) => setSelectedRunId(e.target.value)}
              className="rounded bg-[#171717] border border-[#292929] px-1.5 py-0.5 text-[10px] text-[#FFFFFF]"
            >
              {recentStageLedgers.map((item) => (
                <option key={item.run_id} value={item.run_id}>
                  {item.run_id.slice(0, 12)} ({Math.round(item.total_duration_ms)} ms)
                </option>
              ))}
            </select>
          </label>
        )}
      </div>

      <div className="p-3">
        {!activeLedger || activeLedger.stages.length === 0 ? (
          <p className="text-xs text-[#A3A3A3]">
            Run a chat query to inspect per-node execution latency, cache reuse, fallbacks, and abstentions.
          </p>
        ) : (
          <div className="space-y-2">
            {(activeLedger.fell_back.length > 0 || activeLedger.failed.length > 0) && (
              <div className="flex flex-wrap gap-1.5 text-[10px] font-mono">
                {activeLedger.fell_back.length > 0 && (
                  <span className="px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30">
                    fell_back: {activeLedger.fell_back.join(', ')}
                  </span>
                )}
                {activeLedger.failed.length > 0 && (
                  <span className="px-2 py-0.5 rounded bg-rose-500/15 text-rose-300 border border-rose-500/30">
                    failed: {activeLedger.failed.join(', ')}
                  </span>
                )}
              </div>
            )}

            <div className="space-y-1.5 max-h-56 overflow-y-auto pr-1">
              {activeLedger.stages.map((entry, idx) => {
                const widthPct = Math.max(
                  4,
                  Math.min(100, Math.round(((entry.duration_ms || 0) / maxStageDuration) * 100))
                );
                const status = entry.status.toLowerCase();
                const barTone =
                  status === 'failed'
                    ? 'bg-rose-500'
                    : status === 'fell_back' || status === 'abstained'
                      ? 'bg-amber-500'
                      : status === 'skipped'
                        ? 'bg-slate-600'
                        : 'bg-indigo-500';

                return (
                  <div
                    key={`${entry.stage}-${idx}`}
                    className="p-2 rounded-lg border border-[#242424] bg-[#111111] space-y-1"
                    title={entry.error || undefined}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                      <div className="flex flex-wrap items-center gap-1.5 min-w-0">
                        <span className="font-mono font-semibold text-[#FFFFFF] truncate">
                          {entry.stage}
                        </span>
                        <span
                          className={`px-1.5 py-0.2 rounded text-[9.5px] font-mono uppercase border ${
                            status === 'completed'
                              ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                              : status === 'fell_back' || status === 'abstained'
                                ? 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                                : status === 'failed'
                                  ? 'bg-rose-500/15 text-rose-300 border-rose-500/30'
                                  : 'bg-[#171717] text-[#A3A3A3] border-[#292929]'
                          }`}
                        >
                          {entry.status}
                        </span>
                        {entry.cached && (
                          <span className="px-1.5 py-0.2 rounded text-[9.5px] font-mono bg-sky-500/15 text-sky-300 border border-sky-500/30">
                            cached: true
                          </span>
                        )}
                        {entry.attempts > 1 && (
                          <span className="text-[9.5px] font-mono text-[#A3A3A3]">
                            ×{entry.attempts}
                          </span>
                        )}
                      </div>

                      <span className="font-mono text-[#D4D4D4] shrink-0">
                        {Math.round(entry.duration_ms)} ms
                      </span>
                    </div>

                    <div className="h-1.5 w-full rounded-full bg-[#1C1C1C] overflow-hidden">
                      <div className={`h-full rounded-full ${barTone}`} style={{ width: `${widthPct}%` }} />
                    </div>

                    {entry.error && (
                      <p className="text-[10.5px] font-mono text-amber-300/90 break-words">
                        {entry.error}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
