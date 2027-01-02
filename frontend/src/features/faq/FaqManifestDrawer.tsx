import { useQuery } from '@tanstack/react-query';
import type React from 'react';
import { documentsManifestQueryOptions } from '../../api/queryOptions';

export interface FaqManifestDrawerProps {
  onViewPdf?: (filename: string, pageNumber?: number) => void;
}

export const FaqManifestDrawer: React.FC<FaqManifestDrawerProps> = () => {
  const { data: docs = [], isLoading, error } = useQuery(documentsManifestQueryOptions());

  if (isLoading) {
    return (
      <p className="text-xs text-slate-500 dark:text-slate-400">
        Checking uploaded workspace documents…
      </p>
    );
  }

  if (error) {
    return (
      <p className="text-xs text-amber-700 dark:text-amber-300">
        Workspace upload count is unavailable while the backend is offline.
      </p>
    );
  }

  if (docs.length === 0) {
    return (
      <p className="text-xs text-slate-500 dark:text-slate-400">
        No documents are currently uploaded in this workspace.
      </p>
    );
  }

  const totalPages = docs.reduce((sum, d) => sum + (Number(d.pages) || 0), 0);
  const totalChunks = docs.reduce(
    (sum, d) => sum + (Number(d.chunks_count ?? d.chunks) || 0),
    0
  );

  return (
    <p
      className="text-xs font-medium text-indigo-600 dark:text-indigo-400"
      data-testid="faq-manifest-summary"
    >
      Currently indexed: {docs.length} uploaded document{docs.length === 1 ? '' : 's'} (
      {totalPages} pages · {totalChunks} chunks).
    </p>
  );
};
