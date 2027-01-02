import { Sparkles, X } from 'lucide-react';
import React, { useRef, useState } from 'react';
import { useSlashCommands } from '../../../hooks';
import type { DynamicSuggestion, SourceDocument } from '../../../types';
import {
  type AttachedQueryImage,
  MAX_QUERY_IMAGES,
} from '../utils/imageAttachmentUtils';
import { QueryBoxFormActions } from './QueryBoxFormActions';
import { QueryBoxVoiceError } from './QueryBoxVoiceError';
import { QuerySuggestionsList } from './QuerySuggestionsList';
import { SlashCommandMenu, getCommandIcon } from './SlashCommandMenu';
import { useQueryBoxTypewriter } from './useQueryBoxTypewriter';
import { useTextareaAutoHeight } from './useTextareaAutoHeight';

export interface QueryBoxProps {
  /** Current text query entered by the user */
  query: string;
  /** Callback fired when user types into the textarea */
  onQueryChange: (value: string) => void;
  /** Callback to execute / submit the query */
  onSubmit: () => void;
  /** Callback to abort / stop active generation */
  onAbort: () => void;
  /** Whether query generation is currently in progress */
  isLoading: boolean;
  /** Number of messages in active conversation (0 means empty new chat state) */
  conversationLength: number;
  /** Rotating or static placeholder text */
  placeholderText?: string;
  /** Ref to the textarea element for programmatic focus / selection */
  textareaRef?: React.RefObject<HTMLTextAreaElement | null>;

  // Suggestions state
  showSuggestions: boolean;
  setShowSuggestions: (show: boolean) => void;
  filteredSuggestions: DynamicSuggestion[];
  activeSuggestionIndex: number;
  setActiveSuggestionIndex: React.Dispatch<React.SetStateAction<number>>;

  // Attached sources
  selectedDocs: SourceDocument[];
  isDocReady: (doc: SourceDocument) => boolean;
  onRemoveAttachedDoc: (id: string) => void;
  onOpenSourcesDrawer?: () => void;
  onViewPdf?: (filename: string, pageNumber?: number) => void;

  // Add Source Menu (+ button)
  addSourceMenuOpen: 'input' | 'drawer' | null;
  setAddSourceMenuOpen: React.Dispatch<React.SetStateAction<'input' | 'drawer' | null>>;
  fileInputRef: React.RefObject<HTMLInputElement | null>;
  onFileUpload: (e: React.ChangeEvent<HTMLInputElement>) => void;
  onOpenLibraryPicker: () => void;

  // Research Mode (Fast / Expert)
  parseMode: 'fast' | 'expert';
  setParseMode: (mode: 'fast' | 'expert') => void;
  isOnline: boolean;

  // Speech / Voice
  isListening: boolean;
  isVoiceSpeaking: boolean;
  voiceAudioLevels: number[];
  voiceDurationSec: number;
  formatVoiceDuration: (seconds: number) => string;
  onToggleVoice: () => void;
  onStopVoiceListening: () => void;
  voiceError: string | null;
  onDismissVoiceError: () => void;

  // Multimodal Clipboard / Drop Images & Auto File Routing
  attachedImages?: AttachedQueryImage[];
  onAddImages?: (files: File[]) => void;
  onAddFiles?: (files: File[]) => void;
  onRemoveImage?: (id: string) => void;
  imageAttachError?: string | null;
  onDismissImageError?: () => void;

  /** Optional custom class name applied to outer section */
  className?: string;
}

const QueryBoxBase: React.FC<QueryBoxProps> = ({
  query,
  onQueryChange,
  onSubmit,
  onAbort,
  isLoading,
  conversationLength,
  placeholderText: explicitPlaceholder,
  textareaRef,
  showSuggestions,
  setShowSuggestions,
  filteredSuggestions,
  activeSuggestionIndex,
  setActiveSuggestionIndex,
  selectedDocs,
  isDocReady,
  onRemoveAttachedDoc,
  onOpenSourcesDrawer,
  onViewPdf,
  addSourceMenuOpen,
  setAddSourceMenuOpen,
  fileInputRef,
  onFileUpload,
  onOpenLibraryPicker,
  parseMode,
  setParseMode,
  isOnline,
  isListening,
  isVoiceSpeaking,
  voiceAudioLevels,
  voiceDurationSec,
  formatVoiceDuration,
  onToggleVoice,
  onStopVoiceListening,
  voiceError,
  onDismissVoiceError,
  attachedImages = [],
  onAddImages,
  onAddFiles,
  onRemoveImage,
  imageAttachError = null,
  onDismissImageError,
  className = '',
}) => {
  const dragDepthRef = useRef(0);
  const [isDraggingImages, setIsDraggingImages] = useState(false);
  // 1. Local typewriter placeholder hook (prevents whole-page re-renders on keystroke/idle ticks)
  const animatedPlaceholder = useQueryBoxTypewriter(conversationLength, query, explicitPlaceholder);

  // 2. Local textarea auto-height calculation (isolates scrollHeight reads from parent)
  useTextareaAutoHeight(textareaRef, query, conversationLength);

  const slashCommands = useSlashCommands({
    query,
    onQueryChange: (newQuery) => {
      onQueryChange(newQuery);
      textareaRef?.current?.focus();
    },
    onSelectCommand: (cmd) => {
      if (cmd.name === '/compare' && selectedDocs.length < 2) {
        onOpenLibraryPicker();
      }
    },
    selectedDocCount: selectedDocs.length,
  });

  const activeCmdMatch = query.match(/^(\/[a-zA-Z0-9_-]+)/);
  const activeCmdName = activeCmdMatch ? activeCmdMatch[1].toLowerCase() : null;

  return (
    <section
      data-purpose="rag-prompt-container"
      className={`transition-all duration-300 w-full ${
        addSourceMenuOpen === 'input' ? '-translate-y-2.5 sm:translate-y-0' : 'translate-y-0'
      } ${
        conversationLength > 0
          ? 'sticky bottom-[max(0.5rem,env(safe-area-inset-bottom))] sm:bottom-4 z-30 mt-auto'
          : 'relative mb-1 sm:mb-0'
      } ${className}`}
    >
      {/* Ambient Glow & Shimmer Sweep - Only visible on new chat / empty state (vanishes after first query) */}
      {conversationLength === 0 && (
        <div aria-hidden="true" className="query-aura-glow animate-in fade-in duration-300" />
      )}

      <div className="interactive-query-box">
        {conversationLength === 0 && <div aria-hidden="true" className="beam-shimmer-sweep" />}

        {/* Screen-reader accessible suggestions list */}
        <QuerySuggestionsList
          showSuggestions={showSuggestions}
          filteredSuggestions={filteredSuggestions}
          activeSuggestionIndex={activeSuggestionIndex}
          onQueryChange={onQueryChange}
          setShowSuggestions={setShowSuggestions}
          setActiveSuggestionIndex={setActiveSuggestionIndex}
          textareaRef={textareaRef}
        />

        {/* Slash Command Autocomplete Palette */}
        <SlashCommandMenu
          isOpen={slashCommands.isOpen}
          commands={slashCommands.filteredCommands}
          selectedIndex={slashCommands.selectedIndex}
          onSelectCommand={slashCommands.selectCommand}
          onHoverIndex={slashCommands.setSelectedIndex}
          selectedDocCount={selectedDocs.length}
          onOpenLibraryPicker={onOpenLibraryPicker}
          onClose={slashCommands.dismiss}
        />

        {/* Input Bar on Mobile / Full RAG Card on Desktop */}
        <form
          onDragEnter={(e) => {
            if ((!onAddFiles && !onAddImages) || !Array.from(e.dataTransfer.types).includes('Files')) {
              return;
            }
            e.preventDefault();
            dragDepthRef.current += 1;
            setIsDraggingImages(true);
          }}
          onDragOver={(e) => {
            if ((!onAddFiles && !onAddImages) || !Array.from(e.dataTransfer.types).includes('Files')) {
              return;
            }
            e.preventDefault();
          }}
          onDragLeave={() => {
            dragDepthRef.current = Math.max(0, dragDepthRef.current - 1);
            if (dragDepthRef.current === 0) setIsDraggingImages(false);
          }}
          onDrop={(e) => {
            dragDepthRef.current = 0;
            setIsDraggingImages(false);
            const allFiles = Array.from(e.dataTransfer.files || []);
            if (allFiles.length === 0) return;
            if (onAddFiles) {
              e.preventDefault();
              onAddFiles(allFiles);
              return;
            }
            if (onAddImages) {
              const imgFiles = allFiles.filter((f) => f.type.startsWith('image/'));
              if (imgFiles.length > 0) {
                e.preventDefault();
                onAddImages(imgFiles);
              }
            }
          }}
          onSubmit={(e) => {
            e.preventDefault();
            if (isLoading) {
              onAbort();
            } else {
              setShowSuggestions(false);
              setActiveSuggestionIndex(-1);
              onSubmit();
            }
          }}
          className={`glass-input-container rounded-[26px] sm:rounded-2xl flex flex-row flex-wrap sm:flex-nowrap items-center sm:flex-col sm:items-stretch sm:justify-between relative z-10 transition-colors duration-200 border ${
            isDraggingImages
              ? 'border-indigo-500 ring-2 ring-indigo-500/40 bg-indigo-50/40 dark:bg-indigo-500/10'
              : 'border-slate-300/90 dark:border-white/[0.08]'
          } focus-within:ring-2 focus-within:ring-indigo-500/30 dark:focus-within:ring-indigo-400/40 px-2 py-1 sm:p-3 gap-1 sm:gap-2 ${
            conversationLength === 0
              ? 'min-h-[44px] sm:min-h-[120px]'
              : 'min-h-[44px] sm:min-h-[58px] shadow-lg dark:shadow-2xl backdrop-blur-2xl'
          }`}
        >
          {/* Pasted / Dropped Multimodal Image Attachment Preview Strip */}
          {(attachedImages.length > 0 || imageAttachError) && (
            <div
              className="w-full basis-full order-first sm:order-none flex flex-col gap-1.5 px-1 pb-1"
              data-testid="query-image-attachment-strip"
            >
              {attachedImages.length > 0 && (
                <div className="flex flex-wrap items-center gap-2">
                  {attachedImages.map((img, idx) => (
                    <div
                      key={img.id}
                      className="relative group rounded-xl border border-indigo-200 dark:border-indigo-400/30 bg-white dark:bg-[#171a26] p-0.5 shadow-xs"
                    >
                      <img
                        src={img.dataUri}
                        alt={`Attached query image ${idx + 1}: ${img.name}`}
                        width={48}
                        height={48}
                        className="w-12 h-12 rounded-lg object-cover block"
                      />
                      {onRemoveImage && (
                        <button
                          type="button"
                          onClick={() => onRemoveImage(img.id)}
                          aria-label={`Remove image ${img.name}`}
                          className="absolute -top-1.5 -right-1.5 w-6 h-6 rounded-full bg-slate-900 text-white hover:bg-rose-600 dark:bg-slate-800 dark:hover:bg-rose-600 border border-white/20 flex items-center justify-center shadow-sm cursor-pointer transition-colors"
                        >
                          <X className="w-3 h-3" aria-hidden="true" />
                        </button>
                      )}
                    </div>
                  ))}
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-mono font-semibold bg-indigo-50 text-indigo-700 border border-indigo-200 dark:bg-indigo-500/15 dark:text-indigo-300 dark:border-indigo-400/25">
                    <Sparkles className="w-3 h-3" aria-hidden="true" />
                    <span>
                      Multimodal Vision Active ({attachedImages.length}/{MAX_QUERY_IMAGES})
                    </span>
                  </span>
                </div>
              )}

              {imageAttachError && (
                <div
                  role="status"
                  className="flex items-center justify-between gap-2 px-2.5 py-1 rounded-lg bg-amber-50 dark:bg-amber-500/15 border border-amber-200 dark:border-amber-500/30 text-[11px] text-amber-800 dark:text-amber-200"
                >
                  <span>{imageAttachError}</span>
                  {onDismissImageError && (
                    <button
                      type="button"
                      onClick={onDismissImageError}
                      aria-label="Dismiss image attachment notice"
                      className="p-0.5 hover:opacity-75 cursor-pointer"
                    >
                      <X className="w-3 h-3" aria-hidden="true" />
                    </button>
                  )}
                </div>
              )}
            </div>
          )}
          <div
            className={`order-2 sm:order-1 w-full flex-1 min-w-0 px-1 relative z-20 no-scrollbar ${
              conversationLength === 0 ? 'py-0.5 sm:pt-1 sm:pb-3' : 'py-0.5 sm:pt-0 sm:pb-0.5'
            }`}
          >
            {/* Real-time Voice Listening Floating Badge */}
            {isListening && (
              <div className="absolute -top-7 sm:-top-7.5 left-1 flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-slate-900/90 dark:bg-white/95 text-white dark:text-slate-900 text-[11px] font-medium shadow-md animate-in fade-in slide-in-from-bottom-1 duration-150 pointer-events-none max-w-[88%] truncate z-30">
                <span className="w-1.5 h-1.5 rounded-full bg-rose-500 animate-ping shrink-0" />
                <span className="shrink-0 text-rose-300 dark:text-rose-600 font-semibold">
                  Listening:
                </span>
                <span className="truncate opacity-90">
                  {query.trim() || 'Speak your question...'}
                </span>
              </div>
            )}

            {conversationLength === 0 && !query && (
              <div
                onClick={() => textareaRef?.current?.focus()}
                className="absolute top-1 left-1 right-2 pointer-events-none select-none text-[13px] sm:text-base leading-snug sm:leading-relaxed font-normal overflow-hidden whitespace-nowrap text-ellipsis"
                aria-hidden="true"
              >
                {isListening ? (
                  <span className="text-rose-500 dark:text-rose-400 font-medium animate-pulse flex items-center gap-1.5">
                    <span className="inline-block w-2 h-2 rounded-full bg-rose-500 animate-ping" />
                    Listening... Speak your research inquiry
                  </span>
                ) : (
                  <>
                    <span className="animated-ask-placeholder">{animatedPlaceholder}</span>
                    <span className="hidden sm:inline-block w-[2px] h-[1.15em] bg-indigo-500/85 dark:bg-indigo-400/90 ml-0.5 animated-cursor-blink align-middle rounded-full" />
                  </>
                )}
              </div>
            )}

            {/* Active Slash Command Indicator Chip */}
            {activeCmdName && (
              <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 mb-1.5 rounded-lg bg-indigo-500/15 dark:bg-indigo-500/20 border border-indigo-500/30 text-indigo-700 dark:text-indigo-300 text-xs font-mono font-medium shrink-0 select-none animate-in fade-in">
                {getCommandIcon(activeCmdName)}
                <span>{activeCmdName}</span>
              </div>
            )}

            <textarea
              ref={textareaRef}
              value={query}
              disabled={isLoading}
              role="combobox"
              aria-label="Ask a research inquiry (Cmd/Ctrl + K to focus)"
              aria-expanded={showSuggestions}
              aria-autocomplete="list"
              aria-controls="query-suggestions-list"
              aria-activedescendant={
                showSuggestions && activeSuggestionIndex >= 0
                  ? `query-suggestion-${activeSuggestionIndex}`
                  : undefined
              }
              onChange={(e) => {
                if (isLoading) return;
                const val = e.target.value;
                onQueryChange(val);
                if (val.startsWith('/')) {
                  setShowSuggestions(false);
                } else if (!showSuggestions && val.trim()) {
                  setShowSuggestions(true);
                }
              }}
              onFocus={() => {
                if (isLoading) return;
                if (!query.startsWith('/') && (conversationLength === 0 || query.length > 0)) {
                  setShowSuggestions(true);
                }
              }}
              onPaste={(e) => {
                if (isLoading || !onAddImages) return;
                const items = Array.from(e.clipboardData?.items || []);
                const imageFiles = items
                  .filter((item) => item.type.startsWith('image/'))
                  .map((item) => item.getAsFile())
                  .filter((f): f is File => Boolean(f));
                if (imageFiles.length > 0) {
                  if (!e.clipboardData.getData('text/plain')) {
                    e.preventDefault();
                  }
                  onAddImages(imageFiles);
                }
              }}
              onKeyDown={(e) => {
                if (isLoading) {
                  if (e.key === 'Enter') {
                    e.preventDefault();
                  }
                  return;
                }
                if (slashCommands.isOpen) {
                  if (slashCommands.handleKeyDown(e)) {
                    return;
                  }
                }
                if (e.key === 'ArrowDown') {
                  if (filteredSuggestions.length > 0) {
                    e.preventDefault();
                    if (!showSuggestions) {
                      setShowSuggestions(true);
                      setActiveSuggestionIndex(0);
                    } else {
                      setActiveSuggestionIndex((prev) =>
                        prev < filteredSuggestions.length - 1 ? prev + 1 : 0
                      );
                    }
                  }
                } else if (e.key === 'ArrowUp') {
                  if (filteredSuggestions.length > 0) {
                    e.preventDefault();
                    if (!showSuggestions) {
                      setShowSuggestions(true);
                      setActiveSuggestionIndex(filteredSuggestions.length - 1);
                    } else {
                      setActiveSuggestionIndex((prev) =>
                        prev > 0 ? prev - 1 : filteredSuggestions.length - 1
                      );
                    }
                  }
                } else if (e.key === 'Enter' && !e.shiftKey) {
                  if (
                    showSuggestions &&
                    activeSuggestionIndex >= 0 &&
                    activeSuggestionIndex < filteredSuggestions.length
                  ) {
                    e.preventDefault();
                    const selected = filteredSuggestions[activeSuggestionIndex];
                    onQueryChange(selected.query);
                    setShowSuggestions(false);
                    setActiveSuggestionIndex(-1);
                  } else {
                    e.preventDefault();
                    setShowSuggestions(false);
                    setActiveSuggestionIndex(-1);
                    onSubmit();
                  }
                } else if (e.key === 'Escape') {
                  if (showSuggestions) {
                    e.preventDefault();
                    setShowSuggestions(false);
                    setActiveSuggestionIndex(-1);
                  }
                }
              }}
              className={`w-full bg-transparent border-0 resize-none text-[13.5px] sm:text-[clamp(0.875rem,2vw,1rem)] text-slate-900 dark:text-slate-100 placeholder-slate-400 dark:placeholder-slate-500 focus:ring-0 py-0.5 px-0 leading-snug sm:leading-relaxed font-normal focus:outline-none overflow-y-auto no-scrollbar scrollbar-none [scrollbar-width:none] [-ms-overflow-style:none] [&::-webkit-scrollbar]:hidden disabled:opacity-50 disabled:cursor-not-allowed ${
                conversationLength === 0
                  ? 'min-h-[22px] sm:min-h-[52px]'
                  : 'min-h-[22px] sm:min-h-[24px]'
              } max-h-[96px] sm:max-h-[140px]`}
              style={{
                scrollbarWidth: 'none',
                msOverflowStyle: 'none',
              }}
              placeholder={
                isLoading
                  ? 'AI is responding... (stop response to ask another question)'
                  : isListening
                    ? 'Listening... Speak your research inquiry'
                    : conversationLength === 0
                      ? ''
                      : 'Ask a follow-up inquiry...'
              }
              rows={1}
            />
          </div>

          <QueryBoxFormActions
            query={query}
            isLoading={isLoading}
            conversationLength={conversationLength}
            addSourceMenuOpen={addSourceMenuOpen}
            setAddSourceMenuOpen={setAddSourceMenuOpen}
            fileInputRef={fileInputRef}
            onFileUpload={onFileUpload}
            onOpenLibraryPicker={onOpenLibraryPicker}
            selectedDocs={selectedDocs}
            isDocReady={isDocReady}
            onRemoveAttachedDoc={onRemoveAttachedDoc}
            onOpenSourcesDrawer={onOpenSourcesDrawer}
            onViewPdf={onViewPdf}
            parseMode={parseMode}
            setParseMode={setParseMode}
            isOnline={isOnline}
            isListening={isListening}
            isVoiceSpeaking={isVoiceSpeaking}
            voiceAudioLevels={voiceAudioLevels}
            voiceDurationSec={voiceDurationSec}
            formatVoiceDuration={formatVoiceDuration}
            onToggleVoice={onToggleVoice}
            onStopVoiceListening={onStopVoiceListening}
            onSubmit={onSubmit}
            attachedImagesCount={attachedImages.length}
          />
        </form>

        <QueryBoxVoiceError voiceError={voiceError} onDismiss={onDismissVoiceError} />
      </div>
    </section>
  );
};

export const QueryBox = React.memo(QueryBoxBase);
