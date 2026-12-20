import { AlertTriangle, CheckCircle2, FileSearch, ShieldAlert } from 'lucide-react';
import type React from 'react';
import { CitationBadge } from '../../../components/citations/CitationBadge';
import type { Citation, VerifiedClaim } from '../../../types';

export interface AuditVerifiedClaimsCardProps {
  command?: string | null;
  verifiedClaims?: VerifiedClaim[] | null;
  citations?: Citation[] | null;
  traceabilityScore?: number;
  qualityGateDecision?: string | null;
  onOpenPdfViewer?: (fileName: string, page: number, mode?: 'page' | 'full' | 'view') => void;
}

export const AuditVerifiedClaimsCard: React.FC<AuditVerifiedClaimsCardProps> = ({
  command,
  verifiedClaims,
  citations,
  traceabilityScore,
  qualityGateDecision,
  onOpenPdfViewer,
}) => {
  const claims = Array.isArray(verifiedClaims) ? verifiedClaims : [];
  const citationList = Array.isArray(citations) ? citations : [];
  const isAuditCommand = command === '/audit';

  if (!isAuditCommand && claims.length === 0) {
    return null;
  }

  const supportedCount = claims.filter((c) => c.is_supported).length;
  const pct =
    typeof traceabilityScore === 'number'
      ? Math.round(traceabilityScore <= 1 ? traceabilityScore * 100 : traceabilityScore)
      : claims.length > 0
        ? Math.round((supportedCount / claims.length) * 100)
        : 0;

  const findCitationForClaim = (claim: VerifiedClaim): Citation | undefined => {
    const firstCitIdx = claim.citations_found?.[0];
    if (typeof firstCitIdx === 'number') {
      const byIdx = citationList.find((c) => c.citation_index === firstCitIdx);
      if (byIdx) return byIdx;
    }
    if (claim.bound_chunk_id) {
      const byChunk = citationList.find((c) => c.chunk_id === claim.bound_chunk_id);
      if (byChunk) return byChunk;
    }
    if (typeof claim.primary_page === 'number') {
      const byPage = citationList.find((c) => c.primary_page === claim.primary_page);
      if (byPage) return byPage;
    }
    return citationList[0];
  };

  const body = (
    <div className="space-y-2.5">
      {qualityGateDecision === 'unable_to_verify' && (
        <div className="flex items-center gap-2 p-2.5 rounded-lg bg-amber-50 dark:bg-amber-500/10 border border-amber-300/70 dark:border-amber-500/30 text-[11px] text-amber-900 dark:text-amber-200">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
          <span>
            Quality Gate flagged <code>unable_to_verify</code> — inspect ungrounded or numerically mismatched claims below.
          </span>
        </div>
      )}

      {claims.length === 0 ? (
        <p className="text-xs text-slate-500 dark:text-slate-400">
          No individual claim breakdowns were emitted for this audit run.
        </p>
      ) : (
        <ul className="space-y-2 max-h-72 overflow-y-auto pr-1">
          {claims.map((claim, idx) => {
            const matchedCit = findCitationForClaim(claim);
            const firstCitIdx = claim.citations_found?.[0] ?? matchedCit?.citation_index;
            const resolvedPage = claim.primary_page ?? matchedCit?.primary_page ?? undefined;
            const resolvedFile =
              matchedCit?.pdf_filename || matchedCit?.filename || '';
            const statusUpper = String(claim.status || '').toUpperCase();
            const isNumericWarn =
              statusUpper === 'NUMERICAL_MISMATCH' || claim.numeric_tolerance_passed === false;

            return (
              <li
                key={claim.claim_id || `claim-${idx}`}
                className="p-2.5 rounded-xl border border-slate-200/80 dark:border-white/10 bg-white dark:bg-[#161925] space-y-1.5 text-xs"
              >
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex items-start gap-2 min-w-0 flex-1">
                    {claim.is_supported ? (
                      <CheckCircle2
                        className="w-3.5 h-3.5 text-emerald-600 dark:text-emerald-400 shrink-0 mt-0.5"
                        aria-hidden="true"
                      />
                    ) : (
                      <ShieldAlert
                        className={`w-3.5 h-3.5 shrink-0 mt-0.5 ${
                          isNumericWarn
                            ? 'text-amber-600 dark:text-amber-400'
                            : 'text-rose-600 dark:text-rose-400'
                        }`}
                        aria-hidden="true"
                      />
                    )}
                    <span className="text-slate-800 dark:text-slate-100 leading-snug">
                      {claim.text}
                    </span>
                  </div>

                  <span
                    className={`px-1.5 py-0.5 rounded text-[10px] font-mono font-semibold shrink-0 border ${
                      claim.is_supported
                        ? 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-500/15 dark:text-emerald-300 dark:border-emerald-500/30'
                        : isNumericWarn
                          ? 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-500/15 dark:text-amber-300 dark:border-amber-500/30'
                          : 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-500/15 dark:text-rose-300 dark:border-rose-500/30'
                    }`}
                  >
                    {claim.status || (claim.is_supported ? 'SUPPORTED' : 'UNSUPPORTED')}
                  </span>
                </div>

                <div className="flex flex-wrap items-center gap-2 pl-5 text-[10.5px] font-mono text-slate-500 dark:text-slate-400">
                  {typeof firstCitIdx === 'number' && matchedCit && (
                    <CitationBadge
                      index={firstCitIdx}
                      citation={matchedCit}
                      onViewPdf={onOpenPdfViewer}
                    />
                  )}
                  {resolvedPage && resolvedFile && onOpenPdfViewer && (
                    <button
                      type="button"
                      onClick={() => onOpenPdfViewer(resolvedFile, resolvedPage, 'page')}
                      className="px-1.5 py-0.5 rounded bg-indigo-50 text-indigo-700 border border-indigo-200 hover:bg-indigo-100 dark:bg-indigo-500/15 dark:text-indigo-300 dark:border-indigo-400/30 cursor-pointer"
                    >
                      p.{resolvedPage}
                    </button>
                  )}
                  {typeof claim.numeric_tolerance_passed === 'boolean' && (
                    <span
                      className={`px-1.5 py-0.5 rounded border ${
                        claim.numeric_tolerance_passed
                          ? 'bg-emerald-50/70 text-emerald-700 border-emerald-200 dark:bg-emerald-500/10 dark:text-emerald-300 dark:border-emerald-500/20'
                          : 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-500/15 dark:text-amber-300 dark:border-amber-500/25'
                      }`}
                    >
                      Numeric check: {claim.numeric_tolerance_passed ? 'passed' : 'mismatch'}
                    </span>
                  )}
                  {claim.verification_tier && <span>tier: {claim.verification_tier}</span>}
                  {typeof claim.nli_entailment_prob === 'number' && (
                    <span>NLI: {Math.round(claim.nli_entailment_prob * 100)}%</span>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );

  if (!isAuditCommand) {
    return (
      <details
        className="mt-3 rounded-xl border border-slate-200/80 dark:border-white/10 bg-slate-50/70 dark:bg-[#0f121b] px-3 py-2 text-xs"
        data-testid="audit-verified-claims-card"
      >
        <summary className="cursor-pointer select-none font-semibold text-slate-700 dark:text-slate-200 flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1.5">
            <FileSearch className="w-3.5 h-3.5 text-indigo-500" aria-hidden="true" />
            <span>
              Verified Claims ({supportedCount}/{claims.length} supported)
            </span>
          </span>
          <span className="font-mono text-[11px] text-indigo-600 dark:text-indigo-300">
            Traceability: {pct}%
          </span>
        </summary>
        <div className="pt-2.5">{body}</div>
      </details>
    );
  }

  return (
    <div
      className="mb-3.5 rounded-xl border border-indigo-200/80 dark:border-indigo-400/25 bg-slate-50/80 dark:bg-[#0f121b] p-3.5 space-y-3"
      data-testid="audit-verified-claims-card"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-200/80 dark:border-white/10">
        <div className="flex items-center gap-2 text-xs font-bold text-slate-900 dark:text-white">
          <FileSearch className="w-4 h-4 text-indigo-600 dark:text-indigo-400" aria-hidden="true" />
          <span>/audit Verified Claims Breakdown</span>
        </div>

        <div className="flex items-center gap-2 text-[11px] font-mono">
          <span className="px-2 py-0.5 rounded-full bg-white dark:bg-[#171a26] border border-slate-200 dark:border-white/10 text-slate-700 dark:text-slate-200">
            {supportedCount}/{claims.length} supported
          </span>
          <span className="px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200 dark:bg-indigo-500/15 dark:text-indigo-300 dark:border-indigo-400/30 font-semibold">
            Traceability: {pct}%
          </span>
        </div>
      </div>

      {body}
    </div>
  );
};
