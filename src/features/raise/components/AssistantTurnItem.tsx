import React, { useMemo } from 'react';
import { AnswerMarkdown } from '../../../components/chat/AnswerMarkdown';
import {
  BackendErrorCard,
  ResponseStoppedBanner,
} from '../../../components/chat/BackendErrorCard';
import {
  LiveThoughtDuration,
  ThoughtDuration,
} from '../../../components/chat/QueryLifecycleTracker';
import { computeHistoricalDuration, resolveTurnExecutionTime } from '../../../components/chat/thoughtDurationUtils';
import type { Citation } from '../../../types';
import { getCopyableAnswerText } from '../../../utils/reasoningParser';
import type { ChatMessage, ChatSession, ResponseVersion } from '../types';
import { getTurnQuestionVersions } from '../utils/speechUtils';
import { AssistantActionToolbar } from './AssistantActionToolbar';
import { AuditVerifiedClaimsCard } from './AuditVerifiedClaimsCard';
import { BranchNotifications } from './BranchNotifications';
import { CompareScopeHeader } from './CompareScopeHeader';
import { QualityGateAbstentionBanner } from './QualityGateAbstentionBanner';
import { RerankerTelemetryBar } from './RerankerTelemetryBar';

export interface AssistantTurnItemProps {
  turnIndex: number;
  msg: ChatMessage;
  prevUserMsg?: ChatMessage;
  totalConversationTurns: number;
  isLoading: boolean;
  activeStreamingStage?: Record<string, unknown> | null;
  regeneratingIndex: number | null;
  speakingMessageId: string | null;
  apiBaseUrl: string;
  appMode: string;
  currentSessionId: string | null;
  sessions: ChatSession[];
  forkNotification: any;
  originalNotification: any;
  copiedKey: string | null;
  expandedRespVersionsIndex: number | null;
  setExpandedRespVersionsIndex: React.Dispatch<React.SetStateAction<number | null>>;
  setOriginalNotification: React.Dispatch<React.SetStateAction<any>>;
  runCapabilityProbe: () => Promise<any>;
  handleRegenerateResponse: (idx: number) => void;
  handleCopyText: (text: string, key: string) => void;
  handleToggleSpeak: (text: string, id: string) => void;
  handleForkConversation: (idx: number) => void;
  handleFeedback: (idx: number, rating: 'thumbs_up' | 'thumbs_down') => void;
  handleSwitchResponseVersion: (userIndex: number, targetVersionIndex: number) => void;
  onSelectSession: (session: ChatSession) => void;
  onOpenPdfViewer?: (fileName: string, page: number, mode?: 'page' | 'full' | 'view') => void;
  onOpenSettings: () => void;
  onOpenSourcesDrawer?: () => void;
  onFocusQueryInput?: () => void;
}

export const AssistantTurnItemBase: React.FC<AssistantTurnItemProps> = ({
  turnIndex,
  msg,
  prevUserMsg,
  totalConversationTurns,
  isLoading,
  activeStreamingStage,
  regeneratingIndex,
  speakingMessageId,
  apiBaseUrl,
  appMode,
  currentSessionId,
  sessions,
  forkNotification,
  originalNotification,
  copiedKey,
  expandedRespVersionsIndex,
  setExpandedRespVersionsIndex,
  setOriginalNotification,
  runCapabilityProbe,
  handleRegenerateResponse,
  handleCopyText,
  handleToggleSpeak,
  handleForkConversation,
  handleFeedback,
  handleSwitchResponseVersion,
  onSelectSession,
  onOpenPdfViewer,
  onOpenSettings,
  onOpenSourcesDrawer,
  onFocusQueryInput,
}) => {
  const qVersions = prevUserMsg ? getTurnQuestionVersions(prevUserMsg, msg) : [];
  const currentQIdx = prevUserMsg ? (prevUserMsg.currentQuestionVersionIndex ?? qVersions.length - 1) : 0;
  const activeQVer = qVersions[currentQIdx];
  const respVersions: ResponseVersion[] =
    activeQVer?.responseVersions && activeQVer.responseVersions.length > 0
      ? activeQVer.responseVersions
      : [
          {
            id: `resp-${turnIndex}`,
            text: msg.text || (msg as any).content || '',
            content: (msg as any).content || msg.text || '',
            response: msg.response,
            error: msg.error,
            durationSec: msg.durationSec,
            isStopped: msg.isStopped,
          },
        ];
  const currentRespIdx = activeQVer?.currentResponseVersionIndex ?? respVersions.length - 1;
  const activeResp = respVersions[currentRespIdx] || respVersions[0];
  const currentRespVerNum = currentRespIdx + 1;
  const totalRespVers = respVersions.length;

  const isSpeaking = speakingMessageId === `msg-${turnIndex}`;
  const isRegenerating = regeneratingIndex === turnIndex;
  const isCurrentlyActive = Boolean(
    isLoading &&
      (isRegenerating ||
        (turnIndex === totalConversationTurns - 1 && !msg.error && !msg.isStopped))
  );

  const isStopped = Boolean(activeResp?.isStopped ?? msg.isStopped ?? msg.error?.isAborted);
  const turnError = activeResp?.error || msg.error;

  if (turnError && !isCurrentlyActive && !isStopped) {
    return (
      <div key={`assistant-turn-${turnIndex}`} className="w-full mb-4">
        <BackendErrorCard
          error={turnError}
          targetUrl={apiBaseUrl}
          onRetry={async () => {
            if (turnError.isOffline || appMode === 'offline') {
              await runCapabilityProbe();
            }
            handleRegenerateResponse(turnIndex);
          }}
          onOpenSettings={onOpenSettings}
        />
      </div>
    );
  }

  const calcHistoryDuration = computeHistoricalDuration(
    (prevUserMsg as any)?.created_at,
    (msg as any)?.created_at
  );

  const executionTimeSec = resolveTurnExecutionTime({
    activeRespDuration: activeResp?.durationSec,
    msgDuration: msg.durationSec,
    activeResp,
    msg,
    calcHistoryDuration,
  });

  const hasMultipleVersions = respVersions.length > 1;
  const rawTurnContent = hasMultipleVersions
    ? activeResp?.text ||
      (activeResp as any)?.content ||
      activeResp?.response?.grounded_answer ||
      activeResp?.response?.answer ||
      activeResp?.response?.reply ||
      activeResp?.response?.content ||
      activeResp?.response?.text ||
      msg.text ||
      (msg as any).content ||
      ''
    : msg.text ||
      (msg as any).content ||
      msg.response?.grounded_answer ||
      msg.response?.answer ||
      msg.response?.reply ||
      msg.response?.content ||
      msg.response?.text ||
      activeResp?.text ||
      (activeResp as any)?.content ||
      activeResp?.response?.grounded_answer ||
      activeResp?.response?.answer ||
      '';

  const resolvedContent = rawTurnContent;
  const resolvedResponse = hasMultipleVersions
    ? activeResp?.response
    : (msg.response || activeResp?.response);
  const queryImagesCount =
    activeQVer?.query_images?.length ??
    activeQVer?.query_image_count ??
    prevUserMsg?.query_images?.length ??
    prevUserMsg?.query_image_count ??
    0;
  const copyableContent = useMemo(
    () => getCopyableAnswerText(resolvedContent),
    [resolvedContent]
  );

  const isUngroundedFallback = Boolean(
    !resolvedContent ||
    resolvedContent.toLowerCase().includes('no grounded answer could be synthesized')
  );

  const rawCitations =
    activeResp?.response?.citations ||
    activeResp?.response?.top_chunks ||
    (activeResp as any)?.citations ||
    (activeResp as any)?.sources ||
    msg.response?.citations ||
    msg.response?.top_chunks ||
    (msg as any)?.citations ||
    (msg as any)?.sources ||
    [];

  // Stable citations reference
  const stableCitations = useMemo<Citation[]>(() => {
    return Array.isArray(rawCitations) ? (rawCitations as Citation[]) : [];
  }, [rawCitations]);

  const resolvedUserQuery =
    activeQVer?.question ||
    (prevUserMsg?.questionVersions &&
      prevUserMsg.questionVersions[prevUserMsg.currentQuestionVersionIndex ?? 0]?.question) ||
    prevUserMsg?.text ||
    (prevUserMsg as any)?.content ||
    msg.response?.query ||
    (msg as any)?.query ||
    '';

  const rawCorrectedQuery =
    typeof resolvedResponse?.corrected_query === 'string'
      ? resolvedResponse.corrected_query.trim()
      : '';
  const submittedQuery = typeof resolvedUserQuery === 'string' ? resolvedUserQuery.trim() : '';
  const correctedQuery =
    rawCorrectedQuery &&
    submittedQuery &&
    rawCorrectedQuery.toLowerCase() !== submittedQuery.toLowerCase()
      ? rawCorrectedQuery
      : null;

  return (
    <div
      key={`assistant-turn-${turnIndex}`}
      className="flex flex-col items-start w-full max-w-[min(100%,clamp(42rem,90vw,56rem))] mx-auto"
    >
      {/* Thought Duration Header OUTSIDE response box */}
      {isCurrentlyActive ? (
        <div className="flex items-center justify-between w-full mb-1.5 px-0.5">
          <LiveThoughtDuration
            startTimeMs={msg.startedAtMs || Date.now()}
            stage={
              (typeof activeStreamingStage?.stage === 'string' && activeStreamingStage.stage) ||
              (typeof activeStreamingStage?.node === 'string' && activeStreamingStage.node) ||
              undefined
            }
            stageLabel={
              (typeof activeStreamingStage?.label === 'string' && activeStreamingStage.label) ||
              (typeof activeStreamingStage?.message === 'string' && activeStreamingStage.message) ||
              undefined
            }
            requestId={msg.id || (msg as any).request_id}
          />
        </div>
      ) : Boolean(resolvedContent) && !isUngroundedFallback && executionTimeSec > 0 ? (
        <div className="flex items-center justify-between w-full mb-1.5 px-0.5">
          <ThoughtDuration
            executionTimeSec={executionTimeSec}
            requestId={msg.id || (msg as any).request_id}
          />
        </div>
      ) : null}

      {Boolean(resolvedContent) ? (
        <div className="ai-response-card w-full max-w-[min(100%,clamp(42rem,90vw,56rem))] mx-auto bg-white dark:bg-[#131622] border border-slate-200/90 dark:border-white/[0.08] rounded-2xl rounded-tl-sm p-4 sm:p-5 shadow-sm dark:shadow-xl transition-all">
          {correctedQuery && (
            <div
              role="note"
              aria-label={`Showing results for ${correctedQuery}`}
              data-testid="corrected-query-chip"
              className="mb-2.5 inline-flex flex-wrap items-center gap-1.5 rounded-lg border border-slate-200/80 dark:border-white/10 bg-slate-50/80 dark:bg-white/[0.04] px-2.5 py-1 text-xs text-slate-600 dark:text-slate-300"
            >
              <span className="text-slate-500 dark:text-slate-400">Showing results for:</span>
              <span className="font-medium text-slate-800 dark:text-slate-100">{correctedQuery}</span>
            </div>
          )}
          <QualityGateAbstentionBanner
            decision={resolvedResponse?.quality_gate_decision}
            report={resolvedResponse?.quality_gate_report}
            onOpenSourcesDrawer={onOpenSourcesDrawer}
            onFocusQueryInput={onFocusQueryInput}
          />
          <CompareScopeHeader
            command={resolvedResponse?.command}
            meta={resolvedResponse?.meta}
          />
          {resolvedResponse?.command === '/audit' && (
            <AuditVerifiedClaimsCard
              command={resolvedResponse?.command}
              verifiedClaims={resolvedResponse?.verified_claims}
              citations={stableCitations}
              traceabilityScore={resolvedResponse?.traceability_score}
              qualityGateDecision={resolvedResponse?.quality_gate_decision}
              onOpenPdfViewer={onOpenPdfViewer}
            />
          )}
          <AnswerMarkdown
            content={resolvedContent}
            citations={stableCitations}
            showCitations={true}
            isStreaming={isCurrentlyActive}
            onViewPdf={onOpenPdfViewer}
          />
          {resolvedResponse?.command !== '/audit' && (
            <AuditVerifiedClaimsCard
              command={resolvedResponse?.command}
              verifiedClaims={resolvedResponse?.verified_claims}
              citations={stableCitations}
              traceabilityScore={resolvedResponse?.traceability_score}
              qualityGateDecision={resolvedResponse?.quality_gate_decision}
              onOpenPdfViewer={onOpenPdfViewer}
            />
          )}
          {!isCurrentlyActive && (
            <RerankerTelemetryBar
              queryImagesCount={queryImagesCount}
              multimodalActive={resolvedResponse?.multimodal_active}
              rerankerModeUsed={resolvedResponse?.reranker_mode_used}
              rerankerModelUsed={resolvedResponse?.reranker_model_used}
              vlEscalationReason={resolvedResponse?.vl_escalation_reason}
              visualEvidencePages={resolvedResponse?.visual_evidence_pages}
              synthesisMetadata={resolvedResponse?.synthesis_metadata}
              onOpenPdfViewer={onOpenPdfViewer}
            />
          )}
        </div>
      ) : !isCurrentlyActive ? (
        <div className="ai-response-card w-full max-w-[min(100%,clamp(42rem,90vw,56rem))] mx-auto bg-slate-50 dark:bg-white/[0.03] border border-slate-200/80 dark:border-white/10 rounded-2xl rounded-tl-sm p-4 sm:p-5 shadow-xs transition-all">
          <p className="text-sm text-slate-600 dark:text-slate-300 leading-relaxed">
            No grounded answer could be synthesized from the active documents. Please verify that your document is attached to your drawer, check your model configuration in the Control Center, or click Retry below.
          </p>
        </div>
      ) : null}

      {/* Action Toolbar placed OUTSIDE response box */}
      {!isCurrentlyActive && (
        <div className="w-full flex items-center justify-between px-1 mt-1.5">
          <AssistantActionToolbar
            turnIndex={turnIndex}
            msg={msg}
            resolvedContent={
              copyableContent || 'No grounded answer could be synthesized from the active documents.'
            }
            userQuery={resolvedUserQuery}
            isSpeaking={isSpeaking}
            isRegenerating={isRegenerating}
            isLoading={isLoading}
            copiedKey={copiedKey}
            handleCopyText={handleCopyText}
            handleToggleSpeak={handleToggleSpeak}
            handleRegenerateResponse={handleRegenerateResponse}
            handleForkConversation={handleForkConversation}
            handleFeedback={handleFeedback}
            respVersions={respVersions}
            currentRespIdx={currentRespIdx}
            currentRespVerNum={currentRespVerNum}
            totalRespVers={totalRespVers}
            expandedRespVersionsIndex={expandedRespVersionsIndex}
            setExpandedRespVersionsIndex={setExpandedRespVersionsIndex}
            handleSwitchResponseVersion={handleSwitchResponseVersion}
          />
        </div>
      )}

      {/* Response Stopped Notice */}
      {isStopped && !isCurrentlyActive && (
        <ResponseStoppedBanner
          onRetry={() => handleRegenerateResponse(turnIndex)}
          className="mt-2 mb-1"
        />
      )}

      {/* Branch & Original line banners */}
      <BranchNotifications
        turnIndex={turnIndex}
        totalConversationTurns={totalConversationTurns}
        currentSessionId={currentSessionId}
        sessions={sessions}
        forkNotification={forkNotification}
        originalNotification={originalNotification}
        onSelectSession={onSelectSession}
        setOriginalNotification={setOriginalNotification}
      />
    </div>
  );
};

export const AssistantTurnItem = React.memo(AssistantTurnItemBase);
