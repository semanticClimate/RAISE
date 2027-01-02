import { ChevronRight } from 'lucide-react';
import type React from 'react';
import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { FAQ_CATEGORIES, FAQ_ITEMS, type FaqCategoryId, type FaqItem } from './faqContent';
import { FaqFeedbackCard } from './FaqFeedbackCard';
import { FaqManifestDrawer } from './FaqManifestDrawer';

export interface FaqPanelProps {
  onViewPdf?: (filename: string, pageNumber?: number) => void;
  onCloseParent?: () => void;
}

export const FaqPanel: React.FC<FaqPanelProps> = ({ onViewPdf, onCloseParent }) => {
  const baseId = useId();
  const [activeCategory, setActiveCategory] = useState<FaqCategoryId>('pipeline');
  const [openIds, setOpenIds] = useState<Set<number>>(() => new Set([6]));
  const tabRefs = useRef<Partial<Record<FaqCategoryId, HTMLButtonElement | null>>>({});
  const panelRefs = useRef<Partial<Record<FaqCategoryId, HTMLElement | null>>>({});

  const itemsByCategory = useMemo(() => {
    const map: Record<FaqCategoryId, FaqItem[]> = {
      trust: [],
      pipeline: [],
      scale: [],
    };
    for (const item of FAQ_ITEMS) {
      map[item.category].push(item);
    }
    return map;
  }, []);

  // Support browser Find-in-page (`Cmd/Ctrl+F`) inside inactive tabs via hidden="until-found"
  useEffect(() => {
    const supportsUntilFound = 'onbeforematch' in document.createElement('div');
    const cleanups: Array<() => void> = [];

    for (const cat of FAQ_CATEGORIES) {
      const el = panelRefs.current[cat.id];
      if (!el) continue;

      if (cat.id !== activeCategory) {
        el.setAttribute('hidden', supportsUntilFound ? 'until-found' : '');
      } else {
        el.removeAttribute('hidden');
      }

      const handleBeforeMatch = () => {
        setActiveCategory(cat.id);
      };
      el.addEventListener('beforematch', handleBeforeMatch);
      cleanups.push(() => el.removeEventListener('beforematch', handleBeforeMatch));
    }

    return () => {
      for (const fn of cleanups) fn();
    };
  }, [activeCategory]);

  const handleTabKeyDown = (e: React.KeyboardEvent<HTMLButtonElement>, idx: number) => {
    let nextIdx: number | null = null;
    if (e.key === 'ArrowDown' || e.key === 'ArrowRight') {
      nextIdx = (idx + 1) % FAQ_CATEGORIES.length;
    } else if (e.key === 'ArrowUp' || e.key === 'ArrowLeft') {
      nextIdx = (idx - 1 + FAQ_CATEGORIES.length) % FAQ_CATEGORIES.length;
    } else if (e.key === 'Home') {
      nextIdx = 0;
    } else if (e.key === 'End') {
      nextIdx = FAQ_CATEGORIES.length - 1;
    }

    if (nextIdx !== null) {
      e.preventDefault();
      const targetCat = FAQ_CATEGORIES[nextIdx].id;
      setActiveCategory(targetCat);
      tabRefs.current[targetCat]?.focus();
    }
  };

  const handleItemToggle = useCallback((itemId: number, isOpen: boolean) => {
    setOpenIds((prev) => {
      if (prev.has(itemId) === isOpen) return prev;
      const next = new Set(prev);
      if (isOpen) next.add(itemId);
      else next.delete(itemId);
      return next;
    });
  }, []);

  const renderFaqItem = (item: FaqItem) => (
    <details
      key={item.id}
      open={openIds.has(item.id)}
      onToggle={(e) => handleItemToggle(item.id, e.currentTarget.open)}
      className="faq-details group"
    >
      <summary className="faq-summary flex items-start gap-2.5 py-3 px-1 cursor-pointer list-none select-none rounded-lg hover:bg-slate-50/70 dark:hover:bg-white/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500">
        <ChevronRight
          className="faq-chevron w-4 h-4 mt-0.5 shrink-0 text-slate-400 group-open:text-indigo-500"
          aria-hidden="true"
        />
        <span className="text-sm font-semibold text-slate-900 dark:text-slate-100 leading-snug">
          {item.question}
        </span>
      </summary>

      <div className="pb-4 pt-1 pl-6 pr-1 text-xs sm:text-[13px] text-slate-600 dark:text-slate-300 leading-relaxed space-y-2">
        <p className="font-medium text-slate-800 dark:text-slate-100">{item.summary}</p>
        {item.paragraphs.map((p, idx) => (
          <p key={idx}>{p}</p>
        ))}
        {item.bullets && item.bullets.length > 0 && (
          <ul className="space-y-1.5 pt-1">
            {item.bullets.map((bullet) => (
              <li key={bullet.label} className="flex items-start gap-2">
                <span
                  className="w-1.5 h-1.5 rounded-full bg-indigo-500 mt-1.5 shrink-0"
                  aria-hidden="true"
                />
                <span>
                  <strong className="text-slate-800 dark:text-slate-100">{bullet.label}:</strong>{' '}
                  {bullet.text}
                </span>
              </li>
            ))}
          </ul>
        )}

        {item.dynamicComponent === 'manifest' && <FaqManifestDrawer onViewPdf={onViewPdf} />}
        {item.dynamicComponent === 'feedback' && <FaqFeedbackCard onCloseParent={onCloseParent} />}
      </div>
    </details>
  );

  return (
    <div className="flex flex-col md:flex-row gap-4 md:gap-6 items-start select-text">
      {/* Vertical Category Navigation */}
      <div
        role="tablist"
        aria-label="FAQ Categories"
        aria-orientation="vertical"
        className="w-full md:w-52 shrink-0 flex flex-col gap-1 border-b md:border-b-0 md:border-r border-slate-200/80 dark:border-white/10 pb-3 md:pb-0 md:pr-4"
      >
        {FAQ_CATEGORIES.map((cat, idx) => {
          const isSelected = activeCategory === cat.id;
          const tabId = `${baseId}-tab-${cat.id}`;
          const panelId = `${baseId}-panel-${cat.id}`;

          return (
            <button
              key={cat.id}
              ref={(el) => {
                tabRefs.current[cat.id] = el;
              }}
              id={tabId}
              type="button"
              role="tab"
              aria-selected={isSelected}
              aria-controls={panelId}
              tabIndex={isSelected ? 0 : -1}
              onClick={() => setActiveCategory(cat.id)}
              onKeyDown={(e) => handleTabKeyDown(e, idx)}
              className={`faq-tab relative w-full text-left pl-3.5 pr-2.5 py-2 text-xs sm:text-[13px] font-semibold transition-colors cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 rounded-lg ${
                isSelected
                  ? 'bg-indigo-50/80 text-indigo-700 dark:bg-indigo-500/10 dark:text-indigo-300'
                  : 'text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-slate-200 hover:bg-slate-100/70 dark:hover:bg-white/[0.04]'
              }`}
            >
              {cat.label}
            </button>
          );
        })}
      </div>

      {/* Category Panels */}
      <div className="flex-1 min-w-0 w-full">
        {FAQ_CATEGORIES.map((cat) => {
          const tabId = `${baseId}-tab-${cat.id}`;
          const panelId = `${baseId}-panel-${cat.id}`;
          const items = itemsByCategory[cat.id];

          return (
            <section
              key={cat.id}
              ref={(el) => {
                panelRefs.current[cat.id] = el;
              }}
              id={panelId}
              role="tabpanel"
              aria-labelledby={tabId}
            >
              <div className="divide-y divide-slate-200/80 dark:divide-white/10">
                {items.map(renderFaqItem)}
              </div>
            </section>
          );
        })}
      </div>
    </div>
  );
};
