import { X } from 'lucide-react';
import type React from 'react';
import { useEffect, useId, useRef } from 'react';
import { FaqPanel } from './FaqPanel';

export interface FaqModalProps {
  isOpen: boolean;
  onClose: () => void;
  onViewPdf?: (filename: string, pageNumber?: number) => void;
}

export const FaqModal: React.FC<FaqModalProps> = ({ isOpen, onClose, onViewPdf }) => {
  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const pointerStartedOutsideRef = useRef(false);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    dialog.setAttribute('closedby', 'any');

    if (isOpen && !dialog.open) {
      dialog.showModal();
    } else if (!isOpen && dialog.open) {
      dialog.close();
    }
  }, [isOpen]);

  const handleClose = () => {
    const dialog = dialogRef.current;
    if (dialog) {
      dialog.returnValue = '';
    }
    onClose();
  };

  const isPointOutsideDialog = (e: React.PointerEvent<HTMLDialogElement>) => {
    const dialog = dialogRef.current;
    if (!dialog) return false;
    const rect = dialog.getBoundingClientRect();
    return (
      e.clientX < rect.left ||
      e.clientX > rect.right ||
      e.clientY < rect.top ||
      e.clientY > rect.bottom
    );
  };

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby={titleId}
      onClose={handleClose}
      onPointerDown={(e) => {
        pointerStartedOutsideRef.current = e.target === dialogRef.current && isPointOutsideDialog(e);
      }}
      onPointerUp={(e) => {
        if (
          pointerStartedOutsideRef.current &&
          e.target === dialogRef.current &&
          isPointOutsideDialog(e)
        ) {
          dialogRef.current?.close();
        }
        pointerStartedOutsideRef.current = false;
      }}
      className="faq-dialog p-0 m-auto w-[min(94vw,56rem)] max-h-[88dvh] rounded-2xl border border-slate-200 dark:border-white/10 bg-white dark:bg-[#14161f] text-slate-900 dark:text-slate-100 shadow-2xl overflow-hidden"
    >
      <div className="flex items-center justify-between gap-3 px-5 py-3.5 border-b border-slate-200/80 dark:border-white/10 shrink-0">
        <h1 id={titleId} className="text-base font-bold text-slate-900 dark:text-white truncate">
          FAQ
        </h1>

        <button
          type="button"
          onClick={() => dialogRef.current?.close()}
          aria-label="Close FAQ dialog"
          className="w-8 h-8 rounded-lg flex items-center justify-center text-slate-500 hover:text-slate-900 hover:bg-slate-100 dark:text-slate-400 dark:hover:text-white dark:hover:bg-white/10 transition-colors cursor-pointer shrink-0"
        >
          <X className="w-4 h-4" aria-hidden="true" />
        </button>
      </div>

      <div className="p-5 overflow-y-auto overscroll-contain flex-1 min-h-0">
        <FaqPanel onViewPdf={onViewPdf} onCloseParent={onClose} />
      </div>
    </dialog>
  );
};
