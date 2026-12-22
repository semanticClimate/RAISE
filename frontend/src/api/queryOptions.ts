import { queryOptions } from '@tanstack/react-query';
import { fetchFeedbackStats } from '../services/chat/chatFeedbackApi';
import { sourceService } from '../services/SourceService';
import { systemService } from '../services/SystemService';
import type {
  BackendCapabilities,
  DocumentItem,
  FeedbackStats,
  HardwareTelemetry,
  Neo4jStatus,
  PreflightReport,
} from '../types';

/**
 * Declarative TanStack React Query v5 query definitions.
 * Centralizes query keys, async fetchers, and stale times.
 */

/**
 * Query options for fetching the authoritative document list from ChromaDB / SQLite vault.
 */
export const documentsQueryOptions = () =>
  queryOptions({
    queryKey: ['documents'] as const,
    queryFn: async ({ signal }) => {
      const resp = await sourceService.getDocuments(signal);
      return resp.data?.documents ?? [];
    },
    staleTime: 5_000,
    gcTime: 10 * 60_000,
    refetchInterval: (query) => {
      const docs = query.state.data;
      if (!Array.isArray(docs)) return false;
      const hasProcessing = docs.some((d) => {
        const status = (d?.status || '').toLowerCase();
        return status === 'processing' || d?.is_ingesting === true;
      });
      return hasProcessing ? 2500 : false;
    },
  });

/**
 * Query options for fetching hardware telemetry (GPU VRAM, CPU RAM, active embedding model).
 */
export const hardwareTelemetryQueryOptions = () =>
  queryOptions<HardwareTelemetry | null>({
    queryKey: ['system', 'telemetry'] as const,
    queryFn: async ({ signal }) => {
      const resp = await systemService.getHardwareTelemetry(signal);
      return resp.data ?? null;
    },
    staleTime: 15_000,
    gcTime: 60_000,
  });

/**
 * Query options for fetching Neo4j graph substrate status and node count.
 */
export const neo4jStatusQueryOptions = () =>
  queryOptions<Neo4jStatus | null>({
    queryKey: ['system', 'neo4j'] as const,
    queryFn: async ({ signal }) => {
      const resp = await systemService.getNeo4jStatus(signal);
      return resp.data ?? null;
    },
    staleTime: 30_000,
    gcTime: 2 * 60_000,
  });

/**
 * Query options for full capability health check.
 */
export const backendCapabilitiesQueryOptions = () =>
  queryOptions<BackendCapabilities>({
    queryKey: ['system', 'capabilities'] as const,
    queryFn: async () => {
      return await systemService.probeCapabilities();
    },
    staleTime: 60_000,
    gcTime: 5 * 60_000,
  });

export const documentsManifestQueryOptions = () =>
  queryOptions<DocumentItem[]>({
    queryKey: ['documents', 'manifest'] as const,
    queryFn: async ({ signal }) => {
      const resp = await sourceService.getDocumentsManifest(signal);
      return resp.data?.documents ?? [];
    },
    staleTime: 15_000,
    gcTime: 5 * 60_000,
  });

export const preflightReportQueryOptions = () =>
  queryOptions<{ report: PreflightReport | null; status: number }>({
    queryKey: ['system', 'preflight'] as const,
    queryFn: async ({ signal }) => {
      const resp = await systemService.getPreflightReport(signal);
      return { report: resp.data ?? null, status: resp.status };
    },
    staleTime: 15_000,
    gcTime: 2 * 60_000,
  });

export const feedbackStatsQueryOptions = () =>
  queryOptions<FeedbackStats | null>({
    queryKey: ['feedback', 'stats'] as const,
    queryFn: async ({ signal }) => {
      const resp = await fetchFeedbackStats(signal);
      return resp.data ?? null;
    },
    staleTime: 30_000,
    gcTime: 5 * 60_000,
  });

export const systemConfigQueryOptions = () =>
  queryOptions<Record<string, unknown> | null>({
    queryKey: ['system', 'config'] as const,
    queryFn: async ({ signal }) => {
      const resp = await systemService.getSystemConfig(signal);
      return resp.data ?? null;
    },
    staleTime: 30_000,
    gcTime: 5 * 60_000,
  });
