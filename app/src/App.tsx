import { useEffect, useState } from "react";
import { Download, Maximize, PanelLeftOpen } from "lucide-react";
import { api, initBackend, openExternal, subscribeEvents } from "./api";
import { ChatPanel } from "./components/ChatPanel";
import { Sidebar } from "./components/Sidebar";
import { Toasts } from "./components/ui";
import { toast, useStore } from "./store";
import { CodeView } from "./views/CodeView";
import { FilesView } from "./views/FilesView";
import { ImagesView } from "./views/ImagesView";
import { LibraryView } from "./views/LibraryView";
import { MemoryView } from "./views/MemoryView";
import { MonitorView } from "./views/MonitorView";
import { Onboarding } from "./views/Onboarding";
import { SettingsView, toggleFullscreen } from "./views/SettingsView";

function hexToRgb(hex: string) {
  const m = /^#?([\da-f]{2})([\da-f]{2})([\da-f]{2})$/i.exec(hex);
  return m ? `${parseInt(m[1], 16)}, ${parseInt(m[2], 16)}, ${parseInt(m[3], 16)}` : "229, 72, 77";
}

export function App() {
  const { ready, settings, view, sidebarCollapsed, toggleSidebar, chatId, chats } = useStore();
  const [fatal, setFatal] = useState<string | null>(null);

  useEffect(() => {
    let unsub = () => {};
    (async () => {
      try {
        await initBackend();
        const [bootstrap, hw] = await Promise.all([api("/api/bootstrap"), api("/api/hardware")]);
        useStore.setState({ bootstrap: { ...bootstrap, gpus: hw.gpus }, settings: bootstrap.settings, ready: true });
        useStore.getState().loadChats();
        useStore.getState().loadInstalled();
        api("/api/downloads").then((d: any[]) => useStore.setState({ downloads: Object.fromEntries(d.map((j) => [j.id, j])) }));
        api("/api/llm/status").then((s) => useStore.setState({ llmStatus: s }));
        unsub = subscribeEvents(onEvent);
        if (bootstrap.settings.updates?.check_on_start && bootstrap.settings.updates?.repo) {
          api("/api/updates/check").then((r) => r.app?.status === "update" && toast(`Доступна новая версия NeoAI ${r.app.latest}`, "info")).catch(() => {});
        }
      } catch (e: any) {
        setFatal(e.message || String(e));
      }
    })();
    const onLink = (e: MouseEvent) => {
      const a = (e.target as HTMLElement)?.closest?.("a") as HTMLAnchorElement | null;
      if (a && /^https?:/i.test(a.href) && !a.href.startsWith(location.origin)) {
        e.preventDefault();
        openExternal(a.href).catch(() => {});
      }
    };
    document.addEventListener("click", onLink);
    // Windows: Alt+Shift (смена раскладки) и одиночный Alt окно воспринимает как вызов меню, которого нет,
    // и проигрывает системный звук. Гасим только эти нажатия — сама смена раскладки обрабатывается системой.
    const onAlt = (e: KeyboardEvent) => {
      if (e.altKey && !e.ctrlKey && (e.key === "Alt" || e.key === "Shift")) e.preventDefault();
    };
    window.addEventListener("keydown", onAlt, true);
    window.addEventListener("keyup", onAlt, true);
    const onKey = (e: KeyboardEvent) => { if (e.key === "F11") { e.preventDefault(); toggleFullscreen(); } };
    window.addEventListener("keydown", onKey);
    return () => { unsub(); window.removeEventListener("keydown", onKey); document.removeEventListener("click", onLink); window.removeEventListener("keydown", onAlt, true); window.removeEventListener("keyup", onAlt, true); };
  }, []);

  // применение темы, акцента и размера текста
  useEffect(() => {
    if (!settings) return;
    const root = document.documentElement;
    const apply = () => {
      const dark = settings.theme === "dark" || (settings.theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
      root.dataset.theme = dark ? "dark" : "light";
    };
    apply();
    root.style.setProperty("--accent", settings.accent);
    root.style.setProperty("--accent-rgb", hexToRgb(settings.accent));
    root.style.setProperty("--font-scale", String(settings.font_scale || 1));
    root.lang = settings.language;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, [settings?.theme, settings?.accent, settings?.font_scale, settings?.language]);

  if (fatal) return (
    <div className="wizard"><h1 className="view-title">Не удалось подключиться к ядру NeoAI</h1><p className="view-sub">{fatal}</p>
      <button className="btn primary" onClick={() => location.reload()}>Повторить</button></div>
  );
  if (!ready || !settings) return <div style={{ display: "grid", placeItems: "center", height: "100%" }}><span className="spinner" style={{ width: 28, height: 28 }} /></div>;
  if (!settings.onboarding_done) return <><Onboarding /><Toasts /></>;

  const chat = chats.find((c) => c.id === chatId);
  return (
    <div className="app">
      <Sidebar />
      <main className="main">
        {view === "chat" && (
          <div className="chat-view">
            <div className="topbar">
              {sidebarCollapsed && <button className="icon-btn" onClick={toggleSidebar} title="Показать панель"><PanelLeftOpen size={18} /></button>}
              <div className="title">{chat?.title || "Новый чат"}</div>
              {chat && <button className="icon-btn" title="Экспорт в Markdown" onClick={async () => {
                const md = await api(`/api/chats/${chat.id}/export`);
                const a = document.createElement("a");
                a.href = URL.createObjectURL(new Blob([md], { type: "text/markdown" }));
                a.download = `${chat.title.slice(0, 40)}.md`; a.click();
              }}><Download size={17} /></button>}
              <button className="icon-btn" title="Полный экран (F11)" onClick={toggleFullscreen}><Maximize size={17} /></button>
            </div>
            <ChatPanel chatId={chatId} onCreated={(id) => useStore.setState({ chatId: id })} />
          </div>
        )}
        {view === "images" && <ImagesView />}
        {view === "code" && <CodeView />}
        {view === "files" && <FilesView />}
        {view === "library" && <LibraryView />}
        {view === "monitor" && <MonitorView />}
        {view === "memory" && <MemoryView />}
        {view === "settings" && <SettingsView />}
      </main>
      <Toasts />
    </div>
  );
}

function onEvent(ev: any) {
  const st = useStore.getState();
  switch (ev.type) {
    case "notify":
      if (st.settings?.notifications?.enabled !== false) st.toast(ev.message, ev.level);
      break;
    case "download":
      useStore.setState({ downloads: { ...st.downloads, [ev.job.id]: ev.job } });
      break;
    case "models_changed":
      st.loadInstalled();
      break;
    case "llm_status":
    case "llm_stats":
      api("/api/llm/status").then((s) => useStore.setState({ llmStatus: s })).catch(() => {});
      break;
    case "runtime_progress":
      window.dispatchEvent(new CustomEvent("neoai-runtime-progress", { detail: ev }));
      break;
    case "storage_progress":
      window.dispatchEvent(new CustomEvent("neoai-storage-progress", { detail: ev }));
      break;
    case "storage_changed":
      window.dispatchEvent(new CustomEvent("neoai-storage-changed", { detail: ev }));
      st.loadInstalled();
      api("/api/settings").then((s) => useStore.setState({ settings: s })).catch(() => {});
      break;
    case "settings_changed":
      api("/api/settings").then((s) => useStore.setState({ settings: s })).catch(() => {});
      break;
  }
}
