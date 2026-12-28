import { ArrowRight, Check, Copy, GitFork } from 'lucide-react';
import type React from 'react';
import { useMemo, useState } from 'react';
import { copyMarkdownToClipboard } from '../../../utils/exportFormats';
import { type ParsedMermaidFlowchart, parseMermaidFlowchart } from './mermaidParser';

export interface CodeBlockProps {
  code: string;
  language?: string;
}

const MermaidFlowchartPreview: React.FC<{ graph: ParsedMermaidFlowchart }> = ({ graph }) => {
  const resolveName = (id: string) => {
    const sub = graph.subgraphs.find((s) => s.id === id);
    if (sub) return sub.title;
    const top = graph.topLevelNodes.find((n) => n.id === id);
    if (top) return top.label;
    for (const s of graph.subgraphs) {
      const found = s.nodes.find((n) => n.id === id);
      if (found) return found.label;
    }
    return id;
  };

  return (
    <div
      className="p-4 bg-slate-50 dark:bg-[#0d1018] text-slate-900 dark:text-slate-100 space-y-3"
      data-testid="mermaid-flowchart-preview"
    >
      {graph.topLevelNodes.length > 0 && (
        <div className="flex flex-wrap justify-center gap-2">
          {graph.topLevelNodes.map((node) => (
            <div
              key={node.id}
              className="px-3.5 py-2 rounded-xl border border-indigo-200 dark:border-indigo-400/30 bg-indigo-50/80 dark:bg-indigo-500/15 text-xs font-semibold text-indigo-900 dark:text-indigo-200 shadow-2xs text-center"
            >
              {node.label}
            </div>
          ))}
        </div>
      )}

      {graph.subgraphs.length > 0 && (
        <div
          className={`grid gap-3 ${
            graph.subgraphs.length >= 2 ? 'grid-cols-1 md:grid-cols-2' : 'grid-cols-1'
          }`}
        >
          {graph.subgraphs.map((sub) => (
            <div
              key={sub.id}
              className="rounded-xl border border-slate-200 dark:border-white/10 bg-white dark:bg-[#151824] p-3 space-y-2 shadow-2xs"
            >
              <div className="text-xs font-bold text-slate-900 dark:text-white border-b border-slate-100 dark:border-white/[0.06] pb-1.5">
                {sub.title}
              </div>
              <ul className="space-y-1.5">
                {sub.nodes.map((node) => (
                  <li
                    key={node.id}
                    className="px-2.5 py-1.5 rounded-lg bg-slate-50 dark:bg-[#1b1f2e] border border-slate-200/70 dark:border-white/[0.06] text-xs text-slate-700 dark:text-slate-200"
                  >
                    {node.label}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}

      {graph.edges.length > 0 && (
        <div className="flex flex-wrap gap-1.5 pt-1 border-t border-slate-200/80 dark:border-white/10">
          {graph.edges.map((edge, idx) => (
            <span
              key={`${edge.from}-${edge.to}-${idx}`}
              className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium border ${
                edge.dashed
                  ? 'bg-sky-50 text-sky-800 border-sky-200 dark:bg-sky-500/15 dark:text-sky-300 dark:border-sky-400/25'
                  : 'bg-white text-slate-700 border-slate-200 dark:bg-white/5 dark:text-slate-300 dark:border-white/10'
              }`}
            >
              <span className="truncate max-w-[10rem]">{resolveName(edge.from)}</span>
              <ArrowRight className="w-3 h-3 shrink-0" aria-hidden="true" />
              <span className="truncate max-w-[10rem]">{resolveName(edge.to)}</span>
              {edge.label && (
                <span className="ml-1 font-mono text-[10px] opacity-80">({edge.label})</span>
              )}
            </span>
          ))}
        </div>
      )}
    </div>
  );
};

export const CodeBlock: React.FC<CodeBlockProps> = ({ code, language }) => {
  const [copied, setCopied] = useState(false);
  const isMermaid = language?.toLowerCase() === 'mermaid';
  const parsedMermaid = useMemo(
    () => (isMermaid ? parseMermaidFlowchart(code) : null),
    [isMermaid, code]
  );
  const [showRawCode, setShowRawCode] = useState(false);

  const handleCopy = async () => {
    if (await copyMarkdownToClipboard(code)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <div className="my-3.5 rounded-xl overflow-hidden border border-slate-200 dark:border-slate-800 bg-slate-900 text-slate-100 shadow-2xs">
      <div className="flex items-center justify-between px-3.5 py-1.5 bg-slate-800/80 border-b border-slate-700/60 text-[11px] font-mono text-slate-400">
        <span className="font-medium tracking-wide uppercase flex items-center gap-1.5">
          {parsedMermaid && <GitFork className="w-3.5 h-3.5 text-indigo-400" aria-hidden="true" />}
          <span>{language || 'code'}</span>
        </span>

        <div className="flex items-center gap-1.5">
          {parsedMermaid && (
            <div
              className="inline-flex rounded-md border border-slate-700 overflow-hidden text-[10px]"
              role="group"
              aria-label="Mermaid display view"
            >
              <button
                type="button"
                aria-pressed={!showRawCode}
                onClick={() => setShowRawCode(false)}
                className={`px-2 py-0.5 cursor-pointer transition-colors ${
                  !showRawCode
                    ? 'bg-indigo-600 text-white font-semibold'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                Diagram
              </button>
              <button
                type="button"
                aria-pressed={showRawCode}
                onClick={() => setShowRawCode(true)}
                className={`px-2 py-0.5 cursor-pointer transition-colors ${
                  showRawCode
                    ? 'bg-indigo-600 text-white font-semibold'
                    : 'text-slate-400 hover:text-white'
                }`}
              >
                Code
              </button>
            </div>
          )}

          <button
            type="button"
            onClick={handleCopy}
            aria-label={copied ? 'Copied code' : 'Copy code'}
            title={copied ? 'Copied!' : 'Copy code'}
            className="flex items-center justify-center p-1.5 rounded-md text-xs font-medium text-slate-400 hover:text-white hover:bg-slate-700/60 active:scale-95 transition-all cursor-pointer"
          >
            {copied ? (
              <Check className="w-3.5 h-3.5 text-emerald-400" />
            ) : (
              <Copy className="w-3.5 h-3.5 text-slate-400 hover:text-white" />
            )}
          </button>
        </div>
      </div>

      {parsedMermaid && !showRawCode ? (
        <MermaidFlowchartPreview graph={parsedMermaid} />
      ) : (
        <pre className="p-3.5 overflow-x-auto font-mono text-[12.5px] leading-relaxed">
          <code>{code}</code>
        </pre>
      )}
    </div>
  );
};
