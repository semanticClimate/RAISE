import type React from 'react';

export interface VoiceInputButtonProps {
  isListening: boolean;
  isVoiceSpeaking: boolean;
  voiceAudioLevels: number[];
  voiceDurationSec: number;
  hasSpeechContent: boolean;
  onToggleVoice: () => void;
  onSubmitVoice: () => void;
  formatVoiceDuration?: (sec: number) => string;
}

export const VoiceInputButton: React.FC<VoiceInputButtonProps> = () => {
  return (
    <button
      type="button"
      disabled
      title="Voice input (STT) — Coming Soon"
      aria-label="Voice query (Coming Soon)"
      aria-disabled="true"
      data-testid="voice-query-start-button"
      className="inline-flex items-center gap-1 px-1.5 py-1 rounded-lg text-slate-400 dark:text-slate-500 opacity-60 cursor-not-allowed select-none"
    >
      <svg
        aria-hidden="true"
        className="w-3.5 h-3.5 sm:w-4 sm:h-4 shrink-0"
        fill="none"
        stroke="currentColor"
        viewBox="0 0 24 24"
      >
        <path
          d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z"
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth="2"
        />
      </svg>
      <span className="hidden sm:inline text-[9px] font-semibold uppercase tracking-wide px-1 py-0.5 rounded bg-slate-100 text-slate-500 border border-slate-200 dark:bg-white/5 dark:text-slate-400 dark:border-white/10 leading-none">
        Soon
      </span>
    </button>
  );
};
