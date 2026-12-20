import { ChevronDown, Eye, Layers, ShieldCheck } from 'lucide-react';
import type React from 'react';
import { useState } from 'react';
import { getApiBaseUrl } from '../../../app/config';
import { sourceService } from '../../../services/SourceService';
import type { SynthesisMetadata, VisualEvidencePage } from '../../../types';

export interface RerankerTelemetryBarProps {
  queryImagesCount?: number;
  multimodalActive?: boolean | null;
  rerankerModeUsed?: string | null;
  rerankerModelUsed?: string | null;
  vlEscalationReason?: string | null;
  visualEvidencePages?: VisualEvidencePage[] | null;
  synthesisMetadata?: SynthesisMetadata | null;
  onOpenPdfViewer?: (fileName: string, page: number, mode?: 'page' | 'full' | 'view') => void;
}

export const RerankerTelemetryBar: React.FC<RerankerTelemetryBarProps> = ({
  queryImagesCount = 0,
  multimodalActive,
  rerankerModeUsed,
  rerankerModelUsed,
  vlEscalationReason,
  visualEvidencePages,
  synthesisMetadata,
  onOpenPdfViewer,
}) => {
  const [showRerankerDetails, setShowRerankerDetails] = useState(false);
  const [showProbeDetails, setShowProbeDetails] = useState(false);

  const isMultimodal = Boolean(
    multimodalActive === true || rerankerModeUsed === 'multimodal' || queryImagesCount > 0
  );
  const showRerankerBadge = Boolean(isMultimodal || rerankerModeUsed);
  const hasContrastiveProbe = Boolean(synthesisMetadata?.contrastive_executed);
  const evidencePages = Array.isArray(visualEvidencePages) ? visualEvidencePages : [];

  if (!showRerankerBadge && !hasContrastiveProbe && evidencePages.length === 0) {
    return null;
  }

  const baseUrl = getApiBaseUrl().replace(/\/+$/, '');

  return (
    <div
      className="mt-3 pt-2.5 border-t border-slate-200/80 dark:border-white/[0.08] space-y-2 text-xs"
      data-testid="reranker-telemetry-bar"
    >
      <div className="flex flex-wrap items-center gap-1.5">
        {showRerankerBadge && (
          <button
            type="button"
            aria-expanded={showRerankerDetails}
            onClick={() => setShowRerankerDetails((prev) => !prev)}
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold border transition-colors cursor-pointer ${
              isMultimodal
                ? 'bg-indigo-50 text-indigo-700 border-indigo-200 hover:bg-indigo-100 dark:bg-indigo-500/15 dark:text-indigo-300 dark:border-indigo-400/30'
                : 'bg-slate-100 text-slate-700 border-slate-200 hover:bg-slate-200/80 dark:bg-white/[0.06] dark:text-slate-300 dark:border-white/10'
            }`}
          >
            {isMultimodal ? (
              <Eye className="w-3 h-3" aria-hidden="true" />
            ) : (
              <Layers className="w-3 h-3" aria-hidden="true" />
            )}
            <span>
              {isMultimodal
                ? rerankerModeUsed === 'multimodal'
                  ? 'Multimodal Vision Active · VL Rerank'
                  : 'Multimodal Vision Active'
                : 'Text Rerank'}
            </span>
            {(rerankerModelUsed || vlEscalationReason) && (
              <ChevronDown
                className={`w-3 h-3 transition-transform ${showRerankerDetails ? 'rotate-180' : ''}`}
                aria-hidden="true"
              />
            )}
          </button>
        )}

        {hasContrastiveProbe && (
          <button
            type="button"
            aria-expanded={showProbeDetails}
            onClick={() => setShowProbeDetails((prev) => !prev)}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-emerald-50 text-emerald-700 border border-emerald-200 hover:bg-emerald-100 dark:bg-emerald-500/15 dark:text-emerald-300 dark:border-emerald-400/30 transition-colors cursor-pointer"
          >
            <ShieldCheck className="w-3 h-3" aria-hidden="true" />
            <span>Verified via Contrastive Probe</span>
            <ChevronDown
              className={`w-3 h-3 transition-transform ${showProbeDetails ? 'rotate-180' : ''}`}
              aria-hidden="true"
            />
          </button>
        )}
      </div>

      {showRerankerDetails && (rerankerModelUsed || vlEscalationReason) && (
        <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-[#0d1018] border border-slate-200/80 dark:border-white/10 flex flex-wrap gap-3 text-[11px] font-mono text-slate-600 dark:text-slate-300">
          {rerankerModelUsed && (
            <span>
              Model: <strong className="text-slate-900 dark:text-white">{rerankerModelUsed}</strong>
            </span>
          )}
          {vlEscalationReason && (
            <span>
              Escalation:{' '}
              <strong className="text-indigo-700 dark:text-indigo-300">{vlEscalationReason}</strong>
            </span>
          )}
        </div>
      )}

      {showProbeDetails && synthesisMetadata && (
        <div className="p-2.5 rounded-xl bg-slate-50 dark:bg-[#0d1018] border border-slate-200/80 dark:border-white/10 space-y-1.5 text-[11px] font-mono text-slate-600 dark:text-slate-300">
          <div className="flex flex-wrap gap-3">
            {synthesisMetadata.selected_profile && (
              <span>
                Winner:{' '}
                <strong className="text-emerald-700 dark:text-emerald-300">
                  {synthesisMetadata.selected_profile}
                </strong>
              </span>
            )}
            {synthesisMetadata.selected_blind_id && (
              <span>Blind ID: {synthesisMetadata.selected_blind_id}</span>
            )}
            {typeof synthesisMetadata.beat_base === 'boolean' && (
              <span>Beat Baseline: {synthesisMetadata.beat_base ? 'Yes' : 'No'}</span>
            )}
          </div>

          {synthesisMetadata.probe_scores && (
            <div className="flex flex-wrap gap-2 pt-1">
              {Object.entries(synthesisMetadata.probe_scores).map(([profile, sc]) => (
                <span
                  key={profile}
                  className="px-2 py-0.5 rounded bg-white dark:bg-[#171a26] border border-slate-200 dark:border-white/10"
                >
                  {profile}: score={sc.score.toFixed(2)}, faith={sc.faithfulness.toFixed(2)} ({sc.gate_decision})
                </span>
              ))}
            </div>
          )}
        </div>
      )}

      {evidencePages.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <span className="text-[11px] font-semibold text-slate-500 dark:text-slate-400">
            Visual Evidence Pages:
          </span>
          {evidencePages.map((ev, idx) => {
            const rawImg =
              ev.page_image_url ||
              sourceService.getSinglePageImageUrl(ev.pdf_filename, ev.page || 1);
            const imgSrc = rawImg.startsWith('/') && baseUrl ? `${baseUrl}${rawImg}` : rawImg;

            return (
              <button
                key={`${ev.pdf_filename}-${ev.page}-${idx}`}
                type="button"
                onClick={() => onOpenPdfViewer?.(ev.pdf_filename, ev.page || 1, 'page')}
                className="inline-flex items-center gap-1.5 pr-2.5 pl-1 py-1 rounded-lg border border-slate-200 dark:border-white/10 bg-slate-50 hover:bg-indigo-50 dark:bg-[#171a26] dark:hover:bg-indigo-500/15 transition-colors cursor-pointer"
                title={`Inspect ${ev.pdf_filename} page ${ev.page}`}
              >
                <img
                  src={imgSrc}
                  alt={`${ev.pdf_filename} page ${ev.page}`}
                  loading="lazy"
                  className="w-7 h-7 rounded object-cover border border-slate-200 dark:border-white/10"
                />
                <span className="text-[11px] font-mono text-slate-700 dark:text-slate-200 truncate max-w-[11rem]">
                  {ev.pdf_filename} p.{ev.page}
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};
