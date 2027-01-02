import { ArrowLeft } from 'lucide-react';
import type React from 'react';
import { Link } from 'react-router-dom';
import { useDocumentViewerStore } from '../../stores/useDocumentViewerStore';
import { PdfViewerModal } from '../raise/components/PdfViewerModal';
import { FaqPanel } from './FaqPanel';

export const FaqPage: React.FC = () => {
  const openDocument = useDocumentViewerStore((s) => s.openDocument);

  return (
    <div className="min-h-dvh bg-white dark:bg-[#0e1017] text-slate-900 dark:text-slate-100">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 py-6 sm:py-10 space-y-5">
        <div className="flex items-center justify-between gap-3 pb-3 border-b border-slate-200/80 dark:border-white/10">
          <h1 className="text-lg sm:text-xl font-bold text-slate-900 dark:text-white">FAQ</h1>

          <Link
            to="/"
            className="inline-flex items-center gap-1.5 text-xs font-semibold text-slate-600 hover:text-slate-900 dark:text-slate-300 dark:hover:text-white transition-colors"
          >
            <ArrowLeft className="w-3.5 h-3.5" aria-hidden="true" />
            <span>Back to Workspace</span>
          </Link>
        </div>

        <FaqPanel
          onViewPdf={(filename, pageNumber) => openDocument(filename, pageNumber)}
        />
      </div>

      <PdfViewerModal />
    </div>
  );
};

export default FaqPage;
