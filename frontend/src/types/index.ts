import type { Citation, PipelineInfo } from '../schemas/chat';

export * from '../schemas/chat';
export * from '../schemas/commands';
export * from '../schemas/common';
export * from '../schemas/graph';
export * from '../schemas/sources';
export * from '../schemas/system';
export * from './telemetry';
export type { RoutingUpdateRequest, RoutingStatusResponse, ProviderRoutingInfo } from '../schemas/system';

export type AppMode = 'mock' | 'connected' | 'degraded' | 'offline';
export type ConfigMode = 'mock' | 'remote' | 'auto';

export interface ResponseVersion {
  id: string;
  text: string;
  content?: string;
  response?: any;
  error?: any;
  durationSec?: number;
  timestamp?: string;
  created_at?: string;
  isStopped?: boolean;
}

export interface QuestionVersion {
  id: string;
  question: string;
  query_images?: string[];
  query_image_count?: number;
  responseVersions: ResponseVersion[];
  currentResponseVersionIndex: number;
  timestamp?: string;
}

export interface ChatMessage {
  role: 'user' | 'assistant';
  text: string;
  content?: string;
  response?: any;
  sources?: string[] | any[];
  citations?: Citation[] | any[];
  error?: any;
  durationSec?: number;
  questionVersions?: QuestionVersion[];
  currentQuestionVersionIndex?: number;
  persistenceFailed?: boolean;
  isStopped?: boolean;
  isThinking?: boolean;
  timestamp?: string;
  created_at?: string;
  startedAtMs?: number;
  feedback?: 'thumbs_up' | 'thumbs_down' | null;
  id?: string;
  pipeline_info?: PipelineInfo;
  mode?: 'fast' | 'expert' | 'conversational';
  query_images?: string[];
  query_image_count?: number;
}

export interface ChatSession {
  id: string;
  title: string;
  timestamp: string;
  messages: ChatMessage[];
  selectedSourceIds?: string[];
  sources?: SourceDocument[] | any[];
  thread_id?: string;
  session_id?: string;
  username?: string;
  created_at?: string;
  updated_at?: string;
  is_saved?: boolean;
  attached_docs?: string[];
  forkedFromSessionId?: string;
  forkedFromTitle?: string;
  forkedAtTurnIndex?: number;
  forkedAtTimestamp?: string;
}

export interface SourceDocument {
  id: string;
  name: string;
  size: string;
  bytes?: number;
  pages: number;
  color: 'rose' | 'indigo' | 'emerald' | 'amber';
  selected: boolean;
  status?: 'ready' | 'processing' | 'failed';
  uploadProgress?: number;
}

export interface DynamicSuggestion {
  query: string;
  title?: string;
  prompt?: string;
  category?: string;
  grounding_confidence?: string;
  complexity?: string;
  relationship_path?: string;
}
