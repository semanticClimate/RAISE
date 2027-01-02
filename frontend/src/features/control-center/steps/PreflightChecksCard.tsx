import { useQuery } from '@tanstack/react-query';
import { Activity, AlertTriangle, CheckCircle2, RefreshCw, XCircle } from 'lucide-react';
import type React from 'react';
import { preflightReportQueryOptions } from '../../../api/queryOptions';

export const PreflightChecksCard: React.FC = () => {
  const { data, isLoading, isFetching, refetch } = useQuery(preflightReportQueryOptions());
  const report = data?.report ?? null;
  const httpStatus = data?.status ?? 0;

  return (
    <div
      className="rounded-xl border border-[#292929] bg-[#0A0A0A] overflow-hidden"
      data-testid="telemetry-preflight-card"
    >
      <div className="min-h-9 px-3.5 py-2 bg-[#111111] border-b border-[#292929] flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Activity className="w-3.5 h-3.5 text-[#A3A3A3]" aria-hidden="true" />
          <span className="text-xs font-medium text-[#FFFFFF]">
            System Preflight Checks (GET /api/preflight)
          </span>
          {report ? (
            <span
              className={`px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold border ${
                report.ok
                  ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                  : 'bg-amber-500/15 text-amber-300 border-amber-500/30'
              }`}
            >
              {report.ok
                ? `HTTP ${httpStatus} · PASS`
                : `HTTP ${httpStatus} · ${report.error_count} fail / ${report.warning_count} warn`}
            </span>
          ) : !isLoading ? (
            <span className="px-2 py-0.5 rounded-full text-[10px] font-mono bg-[#171717] text-[#A3A3A3] border border-[#292929]">
              {httpStatus === 404 ? 'HTTP 404 · Not exposed on active backend' : 'Offline'}
            </span>
          ) : null}
        </div>

        <button
          type="button"
          onClick={() => void refetch()}
          disabled={isFetching}
          className="inline-flex items-center gap-1 px-2 py-1 rounded text-[11px] font-medium text-[#FFFFFF] hover:bg-[#1C1C1C] transition-colors cursor-pointer border border-[#292929] disabled:opacity-50"
        >
          <RefreshCw
            className={`w-2.5 h-2.5 ${isFetching ? 'motion-safe:animate-spin' : ''}`}
            aria-hidden="true"
          />
          <span>Re-run Preflight</span>
        </button>
      </div>

      <div className="p-3 space-y-2 text-xs">
        {isLoading ? (
          <p className="text-[#A3A3A3]">Running preflight checks…</p>
        ) : !report ? (
          <p className="text-[#A3A3A3]">
            {httpStatus === 404
              ? 'This backend instance does not expose GET /api/preflight yet. Core health and routing checks remain active above.'
              : 'Preflight report unavailable while gateway is unreachable.'}
          </p>
        ) : (
          <>
            {report.scrubbed_env_keys && report.scrubbed_env_keys.length > 0 && (
              <div className="px-2.5 py-1.5 rounded-lg bg-[#141414] border border-[#292929] text-[11px] font-mono text-[#A3A3A3]">
                SCRUB_ENV active · {report.scrubbed_env_keys.length} sensitive env keys masked
              </div>
            )}

            <div className="space-y-1.5 max-h-52 overflow-y-auto pr-1">
              {report.checks.map((chk) => {
                const status = chk.status.toLowerCase();
                return (
                  <div
                    key={chk.name}
                    className="p-2.5 rounded-lg border border-[#242424] bg-[#111111] flex items-start justify-between gap-2.5"
                  >
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <div className="flex items-center gap-1.5">
                        {status === 'pass' ? (
                          <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                        ) : status === 'warn' ? (
                          <AlertTriangle className="w-3.5 h-3.5 text-amber-400 shrink-0" />
                        ) : (
                          <XCircle className="w-3.5 h-3.5 text-rose-400 shrink-0" />
                        )}
                        <span className="font-mono font-semibold text-[11px] text-[#FFFFFF]">
                          {chk.name}
                        </span>
                      </div>
                      <p className="text-[11px] text-[#A3A3A3] pl-5">{chk.detail}</p>
                      {chk.remediation && (
                        <p className="text-[11px] text-amber-300/90 pl-5 font-mono">
                          Remediation: {chk.remediation}
                        </p>
                      )}
                    </div>

                    <span
                      className={`px-1.5 py-0.5 rounded text-[10px] font-mono uppercase font-semibold shrink-0 border ${
                        status === 'pass'
                          ? 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30'
                          : status === 'warn'
                            ? 'bg-amber-500/15 text-amber-300 border-amber-500/30'
                            : 'bg-rose-500/15 text-rose-300 border-rose-500/30'
                      }`}
                    >
                      {chk.status}
                    </span>
                  </div>
                );
              })}
            </div>
          </>
        )}
      </div>
    </div>
  );
};
