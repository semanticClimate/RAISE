import { AlertTriangle, FileUp, Search } from 'lucide-react';
import type React from 'react';
import type { QualityGateDecision, QualityGateReport } from '../../../types';

export interface QualityGateAbstentionBannerProps {
  decision?: QualityGateDecision | string | null;
  report?: QualityGateReport | null;
  onOpenSourcesDrawer?: () => void;
  onFocusQueryInput?: () => void;
}

export const QualityGateAbstentionBanner: React.FC<QualityGateAbstentionBannerProps> = ({
  decision,
  report,
  onOpenSourcesDrawer,
  onFocusQueryInput,
}) => {
  if (decision !== 'unable_to_verify' && decision !== 'empty_workspace') {
    return null;
  }

  const isEmpty = decision === 'empty_workspace';

  return (
    <div
      role="status"
      data-testid="quality-gate-abstention-banner"
      className="mb-3 rounded-xl border border-amber-300/80 dark:border-amber-500/35 bg-amber-50/90 dark:bg-amber-500/10 p-3.5 space-y-2.5 text-xs"
    >
      <div className="flex items-start gap-2.5">
        <AlertTriangle
          className="w-4 h-4 text-amber-600 dark:text-amber-400 shrink-0 mt-0.5"
          aria-hidden="true"
        />
        <div className="min-w-0 flex-1 space-y-1">
          <div className="font-semibold text-amber-950 dark:text-amber-200">
            {isEmpty
              ? 'Empty Workspace Abstention — No Relevant Documents Indexed'
              : 'Unverified / Out-of-Scope Abstention'}
          </div>
          <p className="text-amber-900/90 dark:text-amber-200/90 leading-relaxed">
            {report?.rejection_reason ||
              (isEmpty
                ? 'Active workspace documents did not provide matching evidence for this query. Upload PDFs or enable relevant documents in your Sources Drawer.'
                : 'Claim verification did not meet faithfulness thresholds, so RAISE abstained rather than fabricating ungrounded claims or citations.')}
          </p>

          {report && (
            <div className="flex flex-wrap gap-2 pt-0.5 font-mono text-[10.5px] text-amber-900 dark:text-amber-300">
              <span>Faithfulness: {Math.round((report.faithfulness ?? 0) * 100)}%</span>
              <span>Citation errors: {report.citation_errors ?? 0}</span>
              <span>Numeric mismatches: {report.numerical_mismatches ?? 0}</span>
            </div>
          )}
        </div>
      </div>

      {(onOpenSourcesDrawer || onFocusQueryInput) && (
        <div className="flex flex-wrap items-center gap-2 pl-6">
          {onOpenSourcesDrawer && (
            <button
              type="button"
              onClick={onOpenSourcesDrawer}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-amber-900 text-white hover:bg-amber-800 dark:bg-amber-400 dark:text-slate-950 dark:hover:bg-amber-300 text-[11px] font-semibold transition-colors cursor-pointer"
            >
              <FileUp className="w-3 h-3" aria-hidden="true" />
              <span>Upload / Select PDFs</span>
            </button>
          )}
          {onFocusQueryInput && (
            <button
              type="button"
              onClick={onFocusQueryInput}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg border border-amber-400/70 dark:border-amber-400/40 bg-white/80 dark:bg-black/20 text-amber-950 dark:text-amber-200 hover:bg-white text-[11px] font-medium transition-colors cursor-pointer"
            >
              <Search className="w-3 h-3" aria-hidden="true" />
              <span>Refine Query</span>
            </button>
          )}
        </div>
      )}
    </div>
  );
};
