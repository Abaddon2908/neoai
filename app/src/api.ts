// Клиент внутреннего API NeoAI Core.
let BASE = "";
let TOKEN = "";

export const isTauri = () => typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;

export async function initBackend(): Promise<void> {
  if (isTauri()) {
    const { invoke } = await import("@tauri-apps/api/core");
    // Ядро запускается из Rust; ждём готовности (первый запуск может занять время)
    for (let i = 0; i < 240; i++) {
      try {
        const info = await invoke<{ port: number; token: string; ready: boolean; error?: string }>("backend_info");
        if (info.error) throw new Error(info.error);
        if (info.ready) {
          BASE = `http://127.0.0.1:${info.port}`;
          TOKEN = info.token;
          return;
        }
      } catch (e) {
        if (String(e).includes("NeoAI Core")) throw e;
      }
      await new Promise((r) => setTimeout(r, 500));
    }
    throw new Error("Ядро NeoAI не запустилось. Подробности — в журнале %LOCALAPPDATA%\\NeoAI\\core.log");
  }
  const url = new URL(window.location.href);
  TOKEN = url.searchParams.get("token") || localStorage.getItem("neoai_token") || (import.meta.env.VITE_NEOAI_TOKEN as string) || "";
  if (url.searchParams.get("token")) {
    try { localStorage.setItem("neoai_token", TOKEN); } catch { /* приватный режим */ }
  }
  BASE = (import.meta.env.VITE_NEOAI_BASE as string) || "";
}

export const fileUrl = (path: string) => `${BASE}${path}${path.includes("?") ? "&" : "?"}token=${encodeURIComponent(TOKEN)}`;

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export async function api<T = any>(path: string, opts: { method?: string; body?: any; form?: FormData; raw?: boolean } = {}): Promise<T> {
  const headers: Record<string, string> = { "x-neoai-token": TOKEN };
  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["content-type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  const r = await fetch(BASE + path, { method: opts.method || (body ? "POST" : "GET"), headers, body });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch { /* не JSON */ }
    throw new ApiError(msg, r.status);
  }
  if (opts.raw) return r as any;
  const ct = r.headers.get("content-type") || "";
  return (ct.includes("json") ? r.json() : r.text()) as Promise<T>;
}

/** POST с потоковым ответом text/event-stream. */
export async function stream(path: string, body: any, onEvent: (ev: any) => void, signal?: AbortSignal): Promise<void> {
  const r = await fetch(BASE + path, {
    method: "POST",
    headers: { "x-neoai-token": TOKEN, "content-type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!r.ok || !r.body) {
    let msg = `${r.status}`;
    try { msg = (await r.json()).detail; } catch { /* ignore */ }
    throw new ApiError(msg, r.status);
  }
  const reader = r.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf("\n\n")) >= 0) {
      const chunk = buf.slice(0, i);
      buf = buf.slice(i + 2);
      for (const line of chunk.split("\n")) {
        if (line.startsWith("data:")) {
          try { onEvent(JSON.parse(line.slice(5))); } catch { /* неполный JSON */ }
        }
      }
    }
  }
}

/** Глобальные события ядра (уведомления, загрузки, статусы движков). */
export function subscribeEvents(onEvent: (ev: any) => void): () => void {
  let es: EventSource | null = null;
  let closed = false;
  const connect = () => {
    if (closed) return;
    es = new EventSource(fileUrl("/api/events"));
    es.onmessage = (m) => { try { onEvent(JSON.parse(m.data)); } catch { /* ignore */ } };
    es.onerror = () => { es?.close(); setTimeout(connect, 2000); };
  };
  connect();
  return () => { closed = true; es?.close(); };
}

export async function uploadFile(file: File | Blob, name?: string): Promise<any> {
  const fd = new FormData();
  fd.append("file", file, name || (file as File).name || "file");
  return api("/api/uploads", { form: fd });
}

export async function pickFolder(title: string): Promise<string | null> {
  if (isTauri()) {
    const { open } = await import("@tauri-apps/plugin-dialog");
    const r = await open({ directory: true, multiple: false, title });
    return (r as string) || null;
  }
  return window.prompt(`${title}\nВведите полный путь к папке:`) || null;
}

export async function pickFiles(title: string, extensions?: string[]): Promise<string[]> {
  if (isTauri()) {
    const { open } = await import("@tauri-apps/plugin-dialog");
    const r = await open({ multiple: true, title, filters: extensions ? [{ name: "Архивы", extensions }] : undefined });
    return Array.isArray(r) ? (r as string[]) : r ? [r as string] : [];
  }
  const v = window.prompt(`${title}\nПолные пути к файлам через «;»:`);
  return v ? v.split(";").map((x) => x.trim()).filter(Boolean) : [];
}

/** Открыть ссылку во внешнем браузере. */
export async function openExternal(url: string): Promise<void> {
  if (isTauri()) {
    const { openUrl } = await import("@tauri-apps/plugin-opener");
    await openUrl(url);
  } else window.open(url, "_blank", "noopener,noreferrer");
}

export async function pickFile(title: string, extensions?: string[]): Promise<string | null> {
  if (isTauri()) {
    const { open } = await import("@tauri-apps/plugin-dialog");
    const r = await open({ multiple: false, title, filters: extensions ? [{ name: "Модели", extensions }] : undefined });
    return (r as string) || null;
  }
  return window.prompt(`${title}\nВведите полный путь к файлу:`) || null;
}

export const fmtMB = (mb?: number | null) =>
  mb == null ? "—" : mb >= 1024 ? `${(mb / 1024).toFixed(1)} ГБ` : `${Math.round(mb)} МБ`;
export const fmtBytes = (b?: number | null) => (b == null ? "—" : fmtMB(b / 1048576));
export const fileToB64 = (f: Blob): Promise<string> =>
  new Promise((res, rej) => {
    const r = new FileReader();
    r.onload = () => res(String(r.result).split(",")[1]);
    r.onerror = rej;
    r.readAsDataURL(f);
  });
