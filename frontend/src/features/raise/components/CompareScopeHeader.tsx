import { Building2, Landmark } from 'lucide-react';
import type React from 'react';
import { ComparabilityBadge } from '../../../components/chat/ComparabilityBadge';

export interface CompareScopeHeaderProps {
  command?: string | null;
  meta?: Record<string, unknown> | null;
}

function formatScopeBadgeLabel(rawScope: unknown): {
  label: string;
  isApex: boolean;
} | null {
  if (typeof rawScope !== 'string' || !rawScope.trim()) return null;
  const norm = rawScope.toLowerCase();
  if (norm.includes('apex') || norm.includes('council')) {
    return { label: 'Apex Council', isApex: true };
  }
  return { label: 'Constituent Institute', isApex: false };
}

export const CompareScopeHeader: React.FC<CompareScopeHeaderProps> = ({ command, meta }) => {
  if (command !== '/compare') {
    return null;
  }

  const scopeA = formatScopeBadgeLabel(meta?.scope_a);
  const scopeB = formatScopeBadgeLabel(meta?.scope_b);
  const isReconciled = Boolean(meta?.scope_reconciled);

  if (!scopeA && !scopeB && !isReconciled) {
    return null;
  }

  return (
    <div
      className="mb-3 rounded-xl border border-slate-200/80 dark:border-white/10 bg-slate-50/80 dark:bg-[#0f121b] px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs"
      data-testid="compare-scope-header"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-semibold text-slate-600 dark:text-slate-300">Scope Tiers:</span>
        {[
          { tag: 'Doc A', info: scopeA },
          { tag: 'Doc B', info: scopeB },
        ].map(({ tag, info }) =>
          info ? (
            <span
              key={tag}
              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold border ${
                info.isApex
                  ? 'bg-purple-50 text-purple-800 border-purple-200 dark:bg-purple-500/15 dark:text-purple-300 dark:border-purple-400/30'
                  : 'bg-indigo-50 text-indigo-800 border-indigo-200 dark:bg-indigo-500/15 dark:text-indigo-300 dark:border-indigo-400/30'
              }`}
            >
              {info.isApex ? (
                <Landmark className="w-3 h-3" aria-hidden="true" />
              ) : (
                <Building2 className="w-3 h-3" aria-hidden="true" />
              )}
              <span>
                {tag}: {info.label}
              </span>
            </span>
          ) : null
        )}
      </div>

      {isReconciled && <ComparabilityBadge status="CONTEXT_ADJUSTED" />}
    </div>
  );
};
