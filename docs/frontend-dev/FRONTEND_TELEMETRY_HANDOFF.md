# FRONTEND TELEMETRY HANDOFF & IMPLEMENTATION SPECIFICATION

> **Status:** **IMPLEMENTED** on `origin/frontend` (`464a6fa` / `c90cca8`) and `re-testing/frontend/` (`telemetryBridge.ts`, `useBackendConnection.ts`, `StageWaterfallCard.tsx`, `TelemetryDrawer.tsx`).  
> **Target Repository / Branch:** `origin/frontend` & `re-testing:frontend/`  
> **Audience:** RAISE Frontend Engineering Team  
> **Backend Architecture:** Antigravity Developer TUI Workbench (Textual + Rich) & Core Telemetry Event Bus  
> **Author:** Senior Backend Systems Engineer  
> **Date:** November 27, 2026  
> **Version:** 2.1 (Post-Audit + Document Startup & Background Ingestion Telemetry Edition)

---

## 1. Executive Summary & Audit of `origin/frontend`

We fetched and audited `origin/frontend` (commit `3792fe5`). The frontend architecture is clean, modern (React 19 / Vite / Tailwind), and already possesses the foundational hooks for logging and connection management. 

However, to achieve **Zero-Silence Developer Observability** and feed live telemetry into the new **Antigravity TUI Workbench** (specifically Tab 3 `[3] DATA FLOW` and Tab 5 `[5] BROWSER`), seven targeted updates are required.

### Key Audit Findings on `origin/frontend`:
1. **Logging is Currently Local-Only:** `src/utils/terminalLogger.ts` styles logs with `%c` console badges (`[PIPELINE] REQ/RES/ERR`), but does not transmit these events to the backend.
2. **WebSocket Only Handles Pings:** `src/hooks/useBackendConnection.ts` connects to `/ws/traffic`, but ignores incoming backend telemetry frames and never sends client-side error/event payloads.
3. **Missing Correlation on SSE Streams:** `src/api/streamClient.ts` executes `fetch()` for SSE chat queries without attaching the `X-Request-Id` header, causing streaming queries to be disconnected from backend pipeline execution waterfalls.
4. **Uncaught Errors Escape Silently:** Unhandled Promise rejections and global window runtime errors (`window.onerror`) are never captured or forwarded to the backend diagnostics bus.
5. **Vite HMR Disconnected:** Vite Hot Module Reload updates and compilation errors are not forwarded to the developer terminal.

---

## 2. Complete End-to-End Telemetry Data Flow

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                 BROWSER CLIENT (React 19)                              │
│                                                                                        │
│   ┌────────────────────┐   ┌────────────────────┐   ┌──────────────────────────────┐   │
│   │  console.error/warn│   │  window.onerror    │   │  terminalLogger.ts (REQ/RES) │   │
│   └─────────┬──────────┘   └─────────┬──────────┘   └──────────────┬───────────────┘   │
│             │                        │                             │                   │
│             ▼                        ▼                             ▼                   │
│   ┌────────────────────────────────────────────────────────────────────────────────┐   │
│   │                   TelemetryBridge (src/services/telemetryBridge.ts)            │   │
│   └──────────────────────┬──────────────────────────────────┬──────────────────────┘   │
└──────────────────────────┼──────────────────────────────────┼──────────────────────────┘
                           │ (Primary: WebSocket)             │ (Page Unload: Beacon)
                           ▼                                  ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                              FASTAPI BACKEND GATEWAY (:8000)                           │
│                                                                                        │
│   WebSocket: ws://127.0.0.1:8000/ws/telemetry         HTTP: POST /api/telemetry/browser│
│   WebSocket: ws://127.0.0.1:8000/ws/traffic           (Auto-authorized on localhost)   │
│                                  │                                 │                   │
│                                  ▼                                 ▼                   │
│   ┌────────────────────────────────────────────────────────────────────────────────┐   │
│   │          TelemetryBus In-Memory Ring Buffer (backend/src/core/telemetry_bus.py)│   │
│   └──────────────────────┬──────────────────────────────────┬──────────────────────┘   │
└──────────────────────────┼──────────────────────────────────┼──────────────────────────┘
                           │                                  │
                           ▼                                  ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                          ANTIGRAVITY TUI WORKBENCH (Terminal)                          │
│                                                                                        │
│   Tab 3: [3] DATA FLOW ◄──── Correlated by X-Request-Id (client fetch -> stages)       │
│   Tab 5: [5] BROWSER   ◄──── Live console logs, runtime exceptions, Vite HMR           │
│   Right Inspector (b)  ◄──── Expandable JSON payloads & syntax-highlighted tracebacks  │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Step-by-Step Implementation Guide for Frontend Developers

### Step 1: Create `src/types/telemetry.ts` (New File)

Create this file to define all TypeScript interfaces matching the backend telemetry schemas.

```typescript
// frontend/src/types/telemetry.ts

export type TelemetrySource = 'WS' | 'CDP' | 'BEACON' | 'FETCH' | 'CLIENT';
export type TelemetryLevel = 'INFO' | 'WARN' | 'ERROR' | 'DEBUG';
export type TelemetrySubtype =
  | 'console'
  | 'exception'
  | 'unhandled_rejection'
  | 'network'
  | 'hmr'
  | 'navigation'
  | 'system';

export interface BrowserTelemetryPayload {
  source?: TelemetrySource;
  subtype: TelemetrySubtype;
  level: TelemetryLevel;
  message: string;
  url?: string;
  line?: number;
  col?: number;
  stack?: string;
  request_id?: string;
  metadata?: Record<string, unknown>;
  timestamp?: string;
}

export interface NetworkTelemetryMetadata {
  method: string;
  url: string;
  status?: number;
  duration_ms: number;
  request_id?: string;
  error?: string;
  size_bytes?: number;
}

export interface BackendPipelineStageEvent {
  request_id: string;
  stage: string;
  status: 'running' | 'completed' | 'failed';
  duration_ms?: number;
  metrics?: Record<string, unknown>;
  payload_preview?: string;
}
```

---

### Step 2: Create `src/services/telemetryBridge.ts` (New File)

This singleton service manages the WebSocket connection to `/ws/telemetry`, intercepts console logs and global errors, buffers messages when offline, and falls back to `navigator.sendBeacon` upon page unload.

```typescript
// frontend/src/services/telemetryBridge.ts

import { getApiBaseUrl } from '../app/config';
import type { BrowserTelemetryPayload } from '../types/telemetry';

class TelemetryBridge {
  private ws: WebSocket | null = null;
  private queue: BrowserTelemetryPayload[] = [];
  private isConnecting = false;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private initialized = false;

  public init(): void {
    if (this.initialized || typeof window === 'undefined') return;
    this.initialized = true;

    this.connectWebSocket();
    this.interceptConsole();
    this.interceptGlobalErrors();
    this.interceptViteHMR();
    this.setupPageUnloadBeacon();
  }

  private resolveWsUrl(): string {
    const base = getApiBaseUrl();
    const isHttps = base.startsWith('https:');
    const host = base.replace(/^https?:\/\//, '').replace(/\/+$/, '');
    const protocol = isHttps ? 'wss:' : 'ws:';
    return `${protocol}//${host}/ws/telemetry`;
  }

  private resolveBeaconUrl(): string {
    const base = getApiBaseUrl().replace(/\/+$/, '');
    return `${base}/api/telemetry/browser`;
  }

  public connectWebSocket(): void {
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    this.isConnecting = true;

    try {
      const url = this.resolveWsUrl();
      this.ws = new WebSocket(url);

      this.ws.onopen = () => {
        this.isConnecting = false;
        // Flush offline backlog
        while (this.queue.length > 0) {
          const item = this.queue.shift();
          if (item) this.send(item);
        }
      };

      this.ws.onmessage = (event) => {
        try {
          if (event.data === 'ping') {
            this.ws?.send('pong');
            return;
          }
          const parsed = JSON.parse(event.data);
          if (parsed.type === 'pipeline_stage') {
            window.dispatchEvent(new CustomEvent('raise:pipeline_stage', { detail: parsed.data }));
          }
        } catch {
          // Ignore ping / parse errors
        }
      };

      this.ws.onclose = () => {
        this.ws = null;
        this.isConnecting = false;
        this.scheduleReconnect();
      };

      this.ws.onerror = () => {
        try {
          this.ws?.close();
        } catch {
          // ignore
        }
      };
    } catch {
      this.scheduleReconnect();
    }
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer) return;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connectWebSocket();
    }, 4000);
  }

  public send(payload: BrowserTelemetryPayload): void {
    const enriched: BrowserTelemetryPayload = {
      source: 'WS',
      timestamp: new Date().toISOString(),
      ...payload,
    };

    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      try {
        this.ws.send(JSON.stringify(enriched));
      } catch {
        this.queue.push(enriched);
      }
    } else {
      this.queue.push(enriched);
      if (this.queue.length > 150) {
        this.queue.shift(); // Bound memory footprint
      }
    }
  }

  private interceptConsole(): void {
    const origError = console.error;
    const origWarn = console.warn;

    console.error = (...args: unknown[]) => {
      origError.apply(console, args);
      const msg = args.map((a) => (typeof a === 'object' ? JSON.stringify(a) : String(a))).join(' ');
      // Avoid infinite feedback loops
      if (msg.includes('[PIPELINE]') || msg.includes('[RAISE Telemetry]')) return;
      this.send({
        subtype: 'console',
        level: 'ERROR',
        message: msg,
      });
    };

    console.warn = (...args: unknown[]) => {
      origWarn.apply(console, args);
      const msg = args.map((a) => (typeof a === 'object' ? JSON.stringify(a) : String(a))).join(' ');
      if (msg.includes('[PIPELINE]') || msg.includes('[RAISE Telemetry]')) return;
      this.send({
        subtype: 'console',
        level: 'WARN',
        message: msg,
      });
    };
  }

  private interceptGlobalErrors(): void {
    window.addEventListener('error', (event: ErrorEvent) => {
      this.send({
        subtype: 'exception',
        level: 'ERROR',
        message: event.message || 'Uncaught client exception',
        url: event.filename,
        line: event.lineno,
        col: event.colno,
        stack: event.error?.stack,
      });
    });

    window.addEventListener('unhandledrejection', (event: PromiseRejectionEvent) => {
      const reason = event.reason;
      this.send({
        subtype: 'unhandled_rejection',
        level: 'ERROR',
        message: typeof reason === 'string' ? reason : reason?.message || 'Unhandled Promise Rejection',
        stack: reason?.stack,
      });
    });
  }

  private interceptViteHMR(): void {
    if (import.meta.hot) {
      import.meta.hot.on('vite:beforeUpdate', (event: { updates?: Array<{ path: string }> }) => {
        const paths = event.updates?.map((u) => u.path).join(', ') || 'modules';
        this.send({
          subtype: 'hmr',
          level: 'INFO',
          message: `Vite HMR Updating: ${paths}`,
        });
      });

      import.meta.hot.on('vite:error', (error: { err?: { message?: string; stack?: string }; message?: string }) => {
        this.send({
          subtype: 'hmr',
          level: 'ERROR',
          message: `Vite HMR Compile Error: ${error.err?.message || error.message || 'Build Error'}`,
          stack: error.err?.stack,
        });
      });
    }
  }

  private setupPageUnloadBeacon(): void {
    window.addEventListener('beforeunload', () => {
      if (this.queue.length > 0 && navigator.sendBeacon) {
        try {
          const blob = new Blob([JSON.stringify(this.queue)], { type: 'application/json' });
          navigator.sendBeacon(this.resolveBeaconUrl(), blob);
        } catch {
          // Ignore unload errors
        }
      }
    });
  }
}

export const telemetryBridge = new TelemetryBridge();
```

---

### Step 3: Modify `src/main.tsx` (Initialize on Mount)

In `src/main.tsx`, import `telemetryBridge` and initialize it directly next to `cleanseLegacyStorage()`.

```typescript
// frontend/src/main.tsx

import '@total-typescript/ts-reset';
import React from 'react';
import ReactDOM from 'react-dom/client';
import { App } from './app/App';
import { cleanseLegacyStorage } from './utils/storageCleaner';
import { telemetryBridge } from './services/telemetryBridge'; // <--- ADD THIS IMPORT
import './styles/globals.css';
import 'katex/dist/katex.min.css';

// Purge any stale legacy sessions from browser storage on startup
cleanseLegacyStorage();

// Initialize Antigravity Telemetry Bus bridge early
telemetryBridge.init(); // <--- ADD THIS LINE

const rootElement = document.getElementById('root');
if (!rootElement) {
  throw new Error('Root element #root not found');
}

ReactDOM.createRoot(rootElement).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
```

---

### Step 4: Modify `src/utils/terminalLogger.ts` (Forward Events)

Hook into `logToTerminal()` so every `REQ`, `RES`, `ERR`, and `SYSTEM` event is sent to `telemetryBridge`.

```typescript
// frontend/src/utils/terminalLogger.ts

import { telemetryBridge } from '../services/telemetryBridge'; // <--- ADD THIS IMPORT

export interface TerminalLogEvent {
  type: 'REQ' | 'RES' | 'ERR' | 'MOCK' | 'SYSTEM';
  method?: string;
  endpoint: string;
  payload?: unknown;
  status?: number;
  durationMs?: number;
  message?: string;
  error?: string;
  details?: string;
}

export function logToTerminal(event: TerminalLogEvent) {
  try {
    if (typeof window !== 'undefined') {
      const timeStr = new Date().toLocaleTimeString();
      const prefix = `[PIPELINE]`;

      // 1. Detailed browser console logging with styled badges (EXISTING LOGIC)
      if (event.type === 'REQ') {
        console.log(
          `%c${prefix} REQ %c${event.method || 'GET'} ${event.endpoint} %c(${timeStr})`,
          'background:#2563eb;color:#fff;padding:2px 6px;border-radius:4px;font-weight:bold;font-size:11px;',
          'color:#38bdf8;font-weight:bold;',
          'color:#94a3b8;',
          event.details || event.payload || ''
        );
      } else if (event.type === 'RES') {
        console.log(
          `%c${prefix} RES %c${event.method || ''} ${event.endpoint} %cHTTP ${event.status ?? 200} (${event.durationMs ?? 0}ms)`,
          'background:#16a34a;color:#fff;padding:2px 6px;border-radius:4px;font-weight:bold;font-size:11px;',
          'color:#4ade80;font-weight:bold;',
          'color:#94a3b8;',
          event.details || event.message || ''
        );
      } else if (event.type === 'ERR') {
        console.error(
          `%c${prefix} ERR %c${event.method || ''} ${event.endpoint} %c${event.error || 'Failed'} (${event.durationMs ?? 0}ms)`,
          'background:#dc2626;color:#fff;padding:2px 6px;border-radius:4px;font-weight:bold;font-size:11px;',
          'color:#f87171;font-weight:bold;',
          'color:#94a3b8;',
          event.details || ''
        );
      } else if (event.type === 'SYSTEM') {
        console.info(
          `%c${prefix} SYS %c${event.message || event.details || ''}`,
          'background:#7c3aed;color:#fff;padding:2px 6px;border-radius:4px;font-weight:bold;font-size:11px;',
          'color:#c084fc;font-weight:bold;'
        );
      }

      // 2. DISPATCH TO BACKEND TELEMETRY BUS (NEW LOGIC)
      telemetryBridge.send({
        subtype: 'network',
        level: event.type === 'ERR' ? 'ERROR' : event.type === 'REQ' ? 'DEBUG' : 'INFO',
        message: `${event.method || 'API'} ${event.endpoint} ${event.status ? `(HTTP ${event.status})` : ''} ${event.error ? `ERR: ${event.error}` : ''}`.trim(),
        metadata: {
          method: event.method,
          endpoint: event.endpoint,
          status: event.status,
          duration_ms: event.durationMs,
          details: event.details,
        },
      });
    }
  } catch {
    // ignore
  }
}
```

---

### Step 5: Modify `src/api/streamClient.ts` (Inject Correlation Header)

In `src/api/streamClient.ts`, ensure that every streaming fetch request includes the `X-Request-Id` header so that the query is linked to the pipeline waterfall in Tab 3 `[3] DATA FLOW`.

Around line 60 in `src/api/streamClient.ts`:

```typescript
  const headers = new Headers(options.headers || {});
  if (!headers.has('Accept')) {
    headers.set('Accept', 'text/event-stream, application/json, text/plain, */*');
  }
  if (!headers.has('Content-Type') && options.body && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json');
  }

  // ---> INSERT THIS CORRELATION BLOCK <---
  if (!headers.has('X-Request-Id') && !headers.has('X-Request-ID')) {
    const generatedId = `req-${Date.now()}-${Math.random().toString(36).substring(2, 7)}`;
    headers.set('X-Request-Id', generatedId);
  }
  // ----------------------------------------

  const apiKey = getStoredApiKey();
  if (apiKey && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${apiKey}`);
  }
```

---

### Step 6: Modify `src/services/chat/chatSubgraphQuery.ts` (Propagate `request_id`)

In `src/services/chat/chatSubgraphQuery.ts`, around line 35, pass `req.request_id` into the headers of `requestStream()` so that the client and backend use the exact same ID.

```typescript
    const streamRes = await apiClient.requestStream(
      ENDPOINTS.CHAT,
      {
        method: 'POST',
        headers: {
          // ---> ENSURE X-Request-Id IS PASSED IN HEADERS <---
          'X-Request-Id': req.request_id || `req-${Date.now()}-${Math.random().toString(36).substring(2, 7)}`,
        },
        body: JSON.stringify({
          message: req.query,
          query: req.query,
          mode: effectiveMode,
          stream: true,
          chat_history: req.chat_history,
          session_id: req.thread_id,
          thread_id: req.thread_id,
          request_id: req.request_id,
          active_docs:
            req.active_docs && req.active_docs.length > 0 ? req.active_docs : undefined,
          format: 'sse',
          document_filter: req.document_filter,
          hops: req.hops ?? (effectiveMode === 'expert' ? 3 : effectiveMode === 'conversational' ? 0 : 1),
          top_k: req.top_k ?? (effectiveMode === 'expert' ? 8 : effectiveMode === 'conversational' ? 0 : 4),
          parser: req.parser || (effectiveMode === 'expert' ? 'docling' : 'fast'),
          full_potential: effectiveMode === 'expert',
        }),
        signal,
        timeoutMs: 90000,
        onStageUpdate,
      },
      wrappedOnStreamChunk
    );
```

---

### Step 7: Enhance `src/hooks/useBackendConnection.ts` (Real-Time Stage Listener)

In `src/hooks/useBackendConnection.ts`, update `socket.onmessage` around line 350 to parse incoming backend stage events:

```typescript
        socket.onmessage = (event) => {
          if (!isMounted) return;
          try {
            if (event.data === 'ping') {
              socket.send('pong');
              return;
            }
            const parsed = JSON.parse(event.data);
            if (parsed.type === 'pipeline_stage') {
              // Dispatch CustomEvent for any listening UI component (e.g. ChatPanel stage tracker)
              window.dispatchEvent(new CustomEvent('raise:pipeline_stage', { detail: parsed.data }));
            }
          } catch {
            // ignore non-json frames
          }
        };
```

---

## 4. Verification & Testing Checklist

Once the 7 updates above are committed to `frontend/`:

1. **Start RAISE Workbench:**
   ```powershell
   .\START_RAISE.bat
   ```
2. **Open Browser Console (`F12`):**
   * Confirm WebSocket connects cleanly to `ws://127.0.0.1:8000/ws/telemetry`.
3. **Verify in Terminal TUI Tab 5 (`[5] BROWSER`):**
   * Trigger a test warning in DevTools:
     ```javascript
     console.warn("Telemetry test warning from Chrome");
     ```
   * Observe the yellow `▲ [WS] [CONSOLE]` entry appear instantly in Tab 5.
4. **Verify in Terminal TUI Tab 3 (`[3] DATA FLOW`):**
   * Submit a query in the frontend chat UI.
   * Verify that the client's `X-Request-Id` links to the backend pipeline stage waterfall:
     `cache_probe` ──► `gliner_ner` ──► `vector_retrieval` ──► `rerank` ──► `llm_synthesis`.
5. **Inspect Detailed Payloads:**
   * In the TUI, press `b` to open the Inspector Drawer.
   * Highlight any stage or browser event and press `Enter` to see the full JSON payload and timing metrics.

---

## 5. Summary of Modified vs. Added Files

| Action | Path | Description |
| :--- | :--- | :--- |
| **CREATE** | `src/types/telemetry.ts` | Telemetry interfaces and payload types |
| **CREATE** | `src/services/telemetryBridge.ts` | Central WebSocket/Beacon bridge and hooks |
| **MODIFY** | `src/main.tsx` | Invoke `telemetryBridge.init()` on startup |
| **MODIFY** | `src/utils/terminalLogger.ts` | Pipe `logToTerminal()` into `telemetryBridge` |
| **MODIFY** | `src/api/streamClient.ts` | Inject `X-Request-Id` on streaming calls |
| **MODIFY** | `src/services/chat/chatSubgraphQuery.ts` | Forward `req.request_id` in headers |
| **MODIFY** | `src/hooks/useBackendConnection.ts` | Dispatch `raise:pipeline_stage` events |

---

## 6. Startup Experience Fix: Control Center Auto-Open & Session State Restoration

### 6.1 Issue Diagnosis
When the web application is loaded in a browser (`http://localhost:5173`):
1. **Control Center Modal Pops Up on Startup:** The dark hardware & inference modal ("Control Center") unexpectedly covers the screen on initial launch instead of letting the user interact directly with the research canvas.
2. **Always Starts on a Blank "New Chat":** Even after conducting multi-turn research inquiries, reloading the tab or opening the browser resets the view back to the empty hero banner ("Welcome to RAISE") instead of restoring the user's latest conversation.

---

### 6.2 Backend Changes Already Implemented (No Action Required from Frontend)
To eliminate client-side onboarding traps, the backend team has already implemented the following improvements:
1. **Guaranteed `first_run_completed: true` in `/api/system/config`:**
   In `backend/src/features/system/config_service.py`, `first_run_completed` is now dynamically resolved to `true` whenever core models (`google/embeddinggemma-2`, `BAAI/bge-reranker-v2-m3`, `FineCat-NLI`) are present and an active inference engine (`gemini`, `vllm`, `ollama`, or `groq`) is running.
2. **Persistent Setup Marker (`.runtime/setup_completed`):**
   The FastAPI lifespan automatically ensures `.runtime/setup_completed` exists on boot, guaranteeing that the backend never signals an unconfigured first-run state to the frontend.
3. **Clean Launcher URL:**
   `START_RAISE.bat`, `service_runner.py`, and `cdp_bridge.py` launch `http://localhost:5173/` cleanly without any query parameters (such as `?setup=true` or `?control_center=true`) that could force modals open.

---

### 6.3 Required Frontend Modifications

#### Fix A: Stop Control Center from Auto-Popping on Startup

1. **In `src/features/control-center/store/useControlCenterStore.ts`:**
   - Confirm that `isOpen` is strictly initialized to `false`:
     ```typescript
     export const useControlCenterStore = create<ControlCenterState>()(
       persist(
         (set) => ({
           isOpen: false, // Must be strictly false on initial state
           activeTab: 'platform',
     ```
   - Ensure `syncBackendConfig()` never sets `isOpen: true`. It should only update `config` and `baselineConfig`.

2. **In `src/features/raise/hooks/useRaiseController.ts` & `src/features/raise/RaisePage.tsx`:**
   - Verify that there are **no** `useEffect` hooks calling `setOpen(true)` or `openControlCenter(true)` on mount or when `appMode` changes to `'connected'` or `'offline'`.
   - The Control Center modal must **only** open on explicit user actions:
     - User clicks the **Control Center** icon in the sidebar / `UserProfileMenu.tsx`.
     - User clicks the **Connect Gateway** action in `StatusBanners.tsx` when the backend is offline.
     - User clicks **Configure** inside a `BackendErrorCard.tsx` diagnosis.

3. **In `src/features/control-center/components/ControlCenterModal.tsx`:**
   - When the user closes the modal (via the `X` button or after clicking Launch/Start), persist onboarding completion:
     ```typescript
     onClick={() => {
       try {
         localStorage.setItem('raise_onboarding_completed', 'true');
       } catch {}
       setOpen(false);
     }}
     ```

---

#### Fix B: Restore Last Active Session on Launch (Eliminate "Always New Chat")

1. **In `src/features/raise/hooks/useChatSessions.ts` (`updateSessionInMemory`):**
   Currently, `localStorage.setItem(CURRENT_SESSION_KEY, session.id)` only runs when a user clicks an existing session in `handleSelectSession`. When a user types a prompt in a fresh chat, `updateSessionInMemory` creates the session in `raise_recent_sessions_v2`, but never saves `CURRENT_SESSION_KEY`.
   
   **Update `updateSessionInMemory` in `src/features/raise/hooks/useChatSessions.ts`:**
   ```typescript
   // Inside updateSessionInMemory after saveSessionsLocally(updated):
   try {
     localStorage.setItem(CURRENT_SESSION_KEY, effectiveSessionId);
     if (typeof window !== 'undefined' && window.history?.replaceState) {
       const url = new URL(window.location.href);
       url.searchParams.set('session', effectiveSessionId);
       window.history.replaceState({}, document.title, url.toString());
     }
   } catch {}
   ```

2. **In `src/features/raise/utils/sessionStorageUtils.ts` (`getInitialSessionId`):**
   Update `getInitialSessionId()` so that if no URL query param `?session=` and no `CURRENT_SESSION_KEY` exists, it automatically restores the most recent session from `loadSessionsLocally()`:
   ```typescript
   export function getInitialSessionId(): string | null {
     try {
       if (typeof window !== 'undefined') {
         // 1. Check explicit URL query string
         const searchParams = new URLSearchParams(window.location.search);
         const urlSession = searchParams.get('session') || searchParams.get('session_id');
         if (urlSession && urlSession.trim()) {
           return urlSession.trim();
         }

         // 2. Check last active stored session ID
         const stored = localStorage.getItem(CURRENT_SESSION_KEY)?.trim();
         if (stored && stored !== 'new') {
           return stored;
         }

         // 3. Fallback: Automatically restore the user's most recent session
         const recent = loadSessionsLocally();
         if (Array.isArray(recent) && recent.length > 0 && recent[0]?.id) {
           return recent[0].id;
         }
       }
     } catch {}
     return null;
   }
   ```

3. **In `src/features/raise/utils/sessionStorageUtils.ts` (`getInitialConversation`):**
   Ensure `getInitialConversation()` resolves `targetId` using the same fallback logic:
   ```typescript
   export function getInitialConversation(): ChatMessage[] {
     try {
       if (typeof window !== 'undefined') {
         const targetId = getInitialSessionId();
         if (!targetId || targetId === 'new') {
           return [];
         }

         const cached = localStorage.getItem(SESSIONS_STORAGE_KEY);
         if (cached) {
           const parsed = JSON.parse(cached) as ChatSession[];
           const match = parsed.find((s) => s.id === targetId);
           if (match && Array.isArray(match.messages) && match.messages.length > 0) {
             return deduplicateTurns(
               match.messages.map((m: any) => ({
                 ...m,
                 text: m?.text || m?.content || '',
                 content: m?.content || m?.text || '',
               }))
             );
           }
         }
       }
     } catch {}
     return [];
   }
   ```

---

## 7. Frontend Verification & Validation

After implementing Fix A and Fix B:
1. **Reload Browser (`http://localhost:5173`):**
   - Confirm that the UI loads **directly into the research canvas** without the Control Center modal popping up.
   - Confirm that the previous active chat session (or the most recent chat in the sidebar) is automatically restored with its conversation turns and attached source documents.
2. **New Chat Test:**
   - Click **New Chat** (`+` in sidebar).
   - Confirm that a clean conversation view appears with the hero header.
   - Send a query (e.g. *"Summarize NIPGR Annual Report"*).
   - Reload the browser page (`F5`).
   - Confirm that the newly created session and its generated answer are preserved and loaded immediately upon page refresh.
3. **Manual Control Center Access:**
   - Click the user profile / settings icon in the bottom-left sidebar.
   - Click **Control Center**.
   - Confirm that the modal opens smoothly on-demand and can be dismissed without breaking the active chat.

---

## 8. Startup Connectivity Probe, Document Ingestion Telemetry & Cache Sync (Nov 27, 2026)

### 8.1 Frontend Telemetry & Connection Alignment (Implemented on `origin/frontend`)

1. **Non-Blocking Heartbeats & Background Upload Telemetry (`src/services/SourceService.ts`, `src/hooks/useBackendConnection.ts`):**
   - `SourceService.uploadPdfs()` now sends `background=true` by default (`config.uploadTimeoutMs` raised to `300000 ms` for synchronous fallback) so once the backend supports `?background=true`, `__RAISE_ACTIVE_OPS__` clears immediately after the initial POST instead of suppressing `useBackendConnection.ts` heartbeats for minutes during PDF parsing.
   - `SourceService.watchDocumentIngestionEvents()` now forwards terminal `'ready'` and `'failed'` ingestion lifecycle events via `telemetryBridge.send({ subtype: 'system', ... })` so TUI Tab 5 `[5] BROWSER` observes background ingestion completion.
2. **Immediate `connected` Transition Before Secondary Probes (`src/stores/modeStore.ts`, `src/services/SystemService.ts`):**
   - `SystemService.probeCapabilities(onReachable)` notifies `modeStore` immediately upon `/api/health` HTTP `200` (without waiting on `/openapi.json`, `/api/hardware-telemetry`, or `/api/system/neo4j-status`), and `scheduleOfflineRetry()` uses progressive startup delays (`800ms`, `1200ms`, `2000ms`, `3000ms`) so `useDocumentLibrary` fetches `/api/documents` immediately on backend availability while `/api/ready` remains advisory.

### 8.2 Pending Backend Telemetry & Startup Alignment (For Backend Team on `origin/backend`)

1. **Run `auto_synchronize_pending_documents()` Before Heavy Neural Warmup (`backend/server.py`):**
   - Currently `server_lifespan` executes `warmup_all_neural_models()` (`embeddinggemma-2`, `bge-reranker-v2-m3`, `FineCat-NLI`) before `auto_synchronize_pending_documents()`. Reordering document sync + cache priming before warmup lets `GET /api/documents` return synchronized files immediately upon `:8000` bind, even while `GET /api/ready` returns `503 warming_up`.
2. **Optional `?background=true` Upload & Cache Invalidation (`documents.py`, `context.py`, `audit_service.py`):**
   - Support `?background=true` on `/api/upload` (returning `200` `status: "processing"` immediately), expose in-progress `document_status` rows in `/api/documents`, emit real phase updates to `/api/documents/{doc_id}/events`, and call `invalidate_documents_cache()` in `/api/documents/scan` and `auto_synchronize_pending_documents()`.
