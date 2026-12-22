import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Activity, ThumbsDown, ThumbsUp } from 'lucide-react';
import type React from 'react';
import { useId, useState } from 'react';
import { feedbackStatsQueryOptions } from '../../api/queryOptions';
import { submitChatFeedback } from '../../services/chat/chatFeedbackApi';
import { useControlCenterStore } from '../control-center/store/useControlCenterStore';

export interface FaqFeedbackCardProps {
  onCloseParent?: () => void;
}

export const FaqFeedbackCard: React.FC<FaqFeedbackCardProps> = ({ onCloseParent }) => {
  const commentId = useId();
  const queryClient = useQueryClient();
  const { data: stats, isLoading: statsLoading } = useQuery(feedbackStatsQueryOptions());

  const [rating, setRating] = useState<'thumbs_up' | 'thumbs_down'>('thumbs_up');
  const [reason, setReason] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitMessage, setSubmitMessage] = useState<{
    kind: 'success' | 'error';
    text: string;
  } | null>(null);

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (isSubmitting) return;

    setIsSubmitting(true);
    setSubmitMessage(null);
    try {
      const resp = await submitChatFeedback({
        session_id: 'faq_workbench_feedback',
        rating,
        reason: reason.trim() || 'FAQ general feedback submission',
        query: 'FAQ #10 Direct Feedback',
      });
      if (resp.error || resp.status >= 400) {
        setSubmitMessage({
          kind: 'error',
          text: resp.error?.message || `Feedback request failed (HTTP ${resp.status}).`,
        });
      } else {
        setReason('');
        setSubmitMessage({
          kind: 'success',
          text: 'Thank you — your feedback was recorded via POST /api/feedback.',
        });
        await queryClient.invalidateQueries({ queryKey: ['feedback', 'stats'] });
      }
    } catch (err) {
      setSubmitMessage({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Unable to send feedback.',
      });
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleOpenPreflight = () => {
    onCloseParent?.();
    const cc = useControlCenterStore.getState();
    cc.setActiveTab('telemetry');
    cc.setOpen(true);
  };

  return (
    <div
      className="mt-2.5 pl-3 border-l-2 border-indigo-500/40 space-y-3"
      data-testid="faq-feedback-card"
    >
      {/* Live aggregate metrics */}
      <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-slate-200/70 dark:border-white/[0.06]">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="font-semibold text-slate-800 dark:text-slate-100">
            Feedback Stats:
          </span>
          {statsLoading ? (
            <span className="text-slate-500 dark:text-slate-400">Loading…</span>
          ) : stats ? (
            <span className="font-mono text-[11px] text-slate-600 dark:text-slate-300">
              👍 {stats.thumbs_up} · 👎 {stats.thumbs_down} ·{' '}
              {Math.round((stats.satisfaction_ratio ?? 0) * 100)}% positive ({stats.total_feedback})
            </span>
          ) : (
            <span className="text-slate-500 dark:text-slate-400 text-[11px]">Unavailable</span>
          )}
        </div>

        <button
          type="button"
          onClick={handleOpenPreflight}
          className="inline-flex items-center gap-1 text-[11px] font-medium text-indigo-600 hover:underline dark:text-indigo-300 cursor-pointer"
        >
          <Activity className="w-3.5 h-3.5" aria-hidden="true" />
          <span>Inspect Preflight Diagnostics</span>
        </button>
      </div>

      {/* Feedback submission form */}
      <form onSubmit={handleSubmit} className="space-y-2.5">
        <fieldset className="space-y-1.5">
          <legend className="text-xs font-medium text-slate-700 dark:text-slate-200">
            How is RAISE performing in this session?
          </legend>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => setRating('thumbs_up')}
              aria-pressed={rating === 'thumbs_up'}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer ${
                rating === 'thumbs_up'
                  ? 'bg-emerald-600 text-white border-emerald-600'
                  : 'bg-white dark:bg-[#161925] text-slate-700 dark:text-slate-300 border-slate-200 dark:border-white/10 hover:bg-slate-100 dark:hover:bg-white/5'
              }`}
            >
              <ThumbsUp className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Helpful</span>
            </button>
            <button
              type="button"
              onClick={() => setRating('thumbs_down')}
              aria-pressed={rating === 'thumbs_down'}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-colors cursor-pointer ${
                rating === 'thumbs_down'
                  ? 'bg-rose-600 text-white border-rose-600'
                  : 'bg-white dark:bg-[#161925] text-slate-700 dark:text-slate-300 border-slate-200 dark:border-white/10 hover:bg-slate-100 dark:hover:bg-white/5'
              }`}
            >
              <ThumbsDown className="w-3.5 h-3.5" aria-hidden="true" />
              <span>Needs Improvement</span>
            </button>
          </div>
        </fieldset>

        <div className="space-y-1">
          <label
            htmlFor={commentId}
            className="block text-xs font-medium text-slate-700 dark:text-slate-300"
          >
            Observations or issue details (optional)
          </label>
          <textarea
            id={commentId}
            rows={2}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="Share citation quality, latency, or parsing notes…"
            className="w-full rounded-lg border border-slate-300 dark:border-white/15 bg-white dark:bg-[#161925] px-2.5 py-1.5 text-xs text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2">
          <button
            type="submit"
            disabled={isSubmitting}
            className="px-3.5 py-1.5 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold disabled:opacity-50 transition-colors cursor-pointer"
          >
            {isSubmitting ? 'Submitting…' : 'Submit Feedback'}
          </button>

          {submitMessage && (
            <p
              role="status"
              aria-live="polite"
              className={`text-xs font-medium ${
                submitMessage.kind === 'success'
                  ? 'text-emerald-700 dark:text-emerald-300'
                  : 'text-rose-700 dark:text-rose-300'
              }`}
            >
              {submitMessage.text}
            </p>
          )}
        </div>
      </form>
    </div>
  );
};
