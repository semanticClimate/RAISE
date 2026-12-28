export interface MermaidNode {
  id: string;
  label: string;
}

export interface MermaidSubgraph {
  id: string;
  title: string;
  nodes: MermaidNode[];
}

export interface MermaidEdge {
  from: string;
  to: string;
  label?: string;
  dashed: boolean;
}

export interface ParsedMermaidFlowchart {
  direction: string;
  topLevelNodes: MermaidNode[];
  subgraphs: MermaidSubgraph[];
  edges: MermaidEdge[];
}

function cleanLabel(raw: string): string {
  return raw.trim().replace(/^["'`]|["'`]$/g, '');
}

function parseNodeDecl(
  segment: string,
  nodeMap: Map<string, MermaidNode>
): { id: string; isNewDecl: boolean; node: MermaidNode } | null {
  const m = segment.trim().match(/^([A-Za-z0-9_.-]+)\s*(?:\[\s*"?([^"\]]*)"?\s*\])?$/);
  if (!m) return null;
  const id = m[1];
  const explicitLabel = m[2] ? cleanLabel(m[2]) : undefined;
  const existing = nodeMap.get(id);
  if (existing) {
    if (explicitLabel && existing.label === id) {
      existing.label = explicitLabel;
    }
    return { id, isNewDecl: false, node: existing };
  }
  const node: MermaidNode = { id, label: explicitLabel || id };
  nodeMap.set(id, node);
  return { id, isNewDecl: Boolean(explicitLabel), node };
}

/**
 * Parses Mermaid `flowchart` / `graph` syntax (including `subgraph ... end` blocks and
 * labelled solid/dashed edges emitted by RAISE `/compare`) without external dependencies.
 */
export function parseMermaidFlowchart(code: string): ParsedMermaidFlowchart | null {
  const lines = code
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l && !l.startsWith('%%'));

  if (lines.length === 0) return null;
  const headerMatch = lines[0].match(/^(?:flowchart|graph)\s+([A-Za-z]+)?/i);
  if (!headerMatch) return null;

  const direction = (headerMatch[1] || 'TD').toUpperCase();
  const nodeMap = new Map<string, MermaidNode>();
  const subgraphs: MermaidSubgraph[] = [];
  const topLevelNodes: MermaidNode[] = [];
  const topLevelIds = new Set<string>();
  const subgraphIds = new Set<string>();
  const edges: MermaidEdge[] = [];

  let activeSubgraph: MermaidSubgraph | null = null;

  for (let i = 1; i < lines.length; i++) {
    const line = lines[i];

    const subMatch = line.match(/^subgraph\s+([A-Za-z0-9_.-]+)(?:\s*\[\s*"?([^"\]]*)"?\s*\])?$/i);
    if (subMatch) {
      const id = subMatch[1];
      const title = cleanLabel(subMatch[2] || id);
      activeSubgraph = { id, title, nodes: [] };
      subgraphIds.add(id);
      subgraphs.push(activeSubgraph);
      continue;
    }

    if (/^end$/i.test(line)) {
      activeSubgraph = null;
      continue;
    }

    const dashedMatch = line.match(/^(.+?)\s*-\.\s*"?([^".]*)"?\s*\.->\s*(.+)$/);
    const solidLabeledMatch = !dashedMatch
      ? line.match(/^(.+?)\s*--\s*"?([^"-]+)"?\s*-->\s*(.+)$/)
      : null;
    const arrowPipeMatch =
      !dashedMatch && !solidLabeledMatch
        ? line.match(/^(.+?)\s*-->\|([^|]+)\|\s*(.+)$/)
        : null;
    const plainMatch =
      !dashedMatch && !solidLabeledMatch && !arrowPipeMatch
        ? line.match(/^(.+?)\s*(?:-->|-\.->)\s*(.+)$/)
        : null;

    const edgeMatch = dashedMatch || solidLabeledMatch || arrowPipeMatch || plainMatch;
    if (edgeMatch) {
      const lhsRaw = edgeMatch[1];
      const hasLabel = Boolean(dashedMatch || solidLabeledMatch || arrowPipeMatch);
      const label = hasLabel ? cleanLabel(edgeMatch[2]) : undefined;
      const rhsRaw = hasLabel ? edgeMatch[3] : edgeMatch[2];
      const dashed = Boolean(dashedMatch) || line.includes('-.->');

      const fromParsed = parseNodeDecl(lhsRaw, nodeMap);
      const toParsed = parseNodeDecl(rhsRaw, nodeMap);
      if (fromParsed && toParsed) {
        if (!subgraphIds.has(fromParsed.id) && !topLevelIds.has(fromParsed.id) && !activeSubgraph) {
          topLevelIds.add(fromParsed.id);
          topLevelNodes.push(fromParsed.node);
        }
        if (!subgraphIds.has(toParsed.id) && !topLevelIds.has(toParsed.id) && !activeSubgraph) {
          topLevelIds.add(toParsed.id);
          topLevelNodes.push(toParsed.node);
        }
        edges.push({ from: fromParsed.id, to: toParsed.id, label, dashed });
      }
      continue;
    }

    const nodeParsed = parseNodeDecl(line, nodeMap);
    if (nodeParsed) {
      if (activeSubgraph) {
        if (!activeSubgraph.nodes.some((n) => n.id === nodeParsed.id)) {
          activeSubgraph.nodes.push(nodeParsed.node);
        }
      } else if (!subgraphIds.has(nodeParsed.id) && !topLevelIds.has(nodeParsed.id)) {
        topLevelIds.add(nodeParsed.id);
        topLevelNodes.push(nodeParsed.node);
      }
    }
  }

  if (subgraphs.length === 0 && topLevelNodes.length === 0 && edges.length === 0) {
    return null;
  }

  return { direction, topLevelNodes, subgraphs, edges };
}
