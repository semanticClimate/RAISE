import type React from 'react';

export interface VoiceTabProps {
  selectedVoiceName: string;
  setSelectedVoiceName: (voiceName: string) => void;
  availableVoices: SpeechSynthesisVoice[];
  isPlayingSample: boolean;
  onPlaySample: () => void;
}

export const VoiceTab: React.FC<VoiceTabProps> = () => {
  return (
    <div className="space-y-6 animate-in fade-in duration-200" data-testid="settings-voice-tab">
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-slate-900 dark:text-white">
            Voice &amp; Read Aloud
          </h3>
          <p className="text-xs text-slate-500 dark:text-[#a8a8a8] mt-1">
            Speech-to-text (STT) dictation and text-to-speech (TTS) read-aloud are planned. Input is
            currently Text + pasted/uploaded images only.
          </p>
        </div>
        <span className="shrink-0 inline-flex items-center px-2.5 py-1 rounded-full text-[10px] font-semibold uppercase tracking-wide bg-amber-50 text-amber-700 border border-amber-200 dark:bg-amber-500/15 dark:text-amber-300 dark:border-amber-500/30">
          Coming Soon
        </span>
      </div>

      {/* Disabled Voice Selector */}
      <div className="space-y-2 opacity-60">
        <label
          htmlFor="voice-tab-select"
          className="text-xs font-semibold text-slate-800 dark:text-slate-200 block"
        >
          Speech Voice
        </label>
        <select
          id="voice-tab-select"
          disabled
          aria-disabled="true"
          aria-label="Speech voice (Coming Soon)"
          defaultValue=""
          className="w-full text-xs bg-slate-100 dark:bg-[#12141d] text-slate-500 dark:text-slate-400 border border-slate-200 dark:border-[#37393b] rounded-xl p-3 cursor-not-allowed shadow-xs"
        >
          <option value="">Coming Soon — Server-backed voices planned</option>
        </select>
      </div>

      {/* Disabled Preview Sample Test Card */}
      <div className="p-4 rounded-2xl bg-slate-50 dark:bg-[#282a2c] border border-slate-200/80 dark:border-[#37393b] space-y-3 opacity-70">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <svg
              aria-hidden="true"
              className="w-4 h-4 text-slate-400 dark:text-slate-500"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              viewBox="0 0 24 24"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                d="M15.536 8.464a5 5 0 010 7.072m2.828-9.9a9 9 0 010 12.728M11 5L6 9H2v6h4l5 4V5z"
              />
            </svg>
            <span className="text-xs font-semibold text-slate-700 dark:text-slate-200">
              Sample Preview
            </span>
          </div>
          <span className="text-[10px] font-semibold uppercase tracking-wide px-1.5 py-0.5 rounded bg-slate-200/70 text-slate-600 dark:bg-white/10 dark:text-slate-300">
            Coming Soon
          </span>
        </div>
        <p className="text-[11px] text-slate-500 dark:text-[#a8a8a8] italic bg-white dark:bg-[#1e1f20] p-2.5 rounded-xl border border-slate-200/60 dark:border-white/5">
          &ldquo;RAISE platform connects hybrid dense and sparse embeddings with real-time GraphRAG
          knowledge reasoning.&rdquo;
        </p>
        <button
          type="button"
          disabled
          aria-disabled="true"
          aria-label="Play voice sample (Coming Soon)"
          className="w-full py-2.5 px-4 rounded-xl bg-slate-200 dark:bg-white/10 text-slate-500 dark:text-slate-400 text-xs font-semibold flex items-center justify-center gap-2 cursor-not-allowed shadow-xs"
        >
          <svg aria-hidden="true" className="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 24 24">
            <path d="M8 5v14l11-7z" />
          </svg>
          <span>Play Voice Sample (Coming Soon)</span>
        </button>
      </div>

      {/* Info notice */}
      <div className="text-[11px] text-slate-500 dark:text-[#a8a8a8] flex items-start gap-2">
        <svg
          aria-hidden="true"
          className="w-4 h-4 shrink-0 text-slate-400 mt-0.5"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
        >
          <circle cx="12" cy="12" r="10" strokeWidth="1.75" />
          <line x1="12" y1="16" x2="12" y2="12" strokeWidth="1.75" />
          <line x1="12" y1="8" x2="12.01" y2="8" strokeWidth="2" />
        </svg>
        <span>
          Browser Web Speech API fallbacks have been disabled to avoid inconsistent cross-browser
          transcription and voice quality. For reading comfort today, enable Dyslexia / Readability
          Mode under Settings &rarr; Theme.
        </span>
      </div>
    </div>
  );
};
