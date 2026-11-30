import { useEffect, useState } from "react";
import { Brain, Code2, Cpu, FolderOpen, Image as ImageIcon, Library, MessageSquarePlus, PanelLeftClose, PanelLeftOpen,
  Search, Settings, Sparkles, Trash2, MessageSquare } from "lucide-react";
import { api } from "../api";
import { useT } from "../i18n";
import { useStore, View } from "../store";

const NAV: { view: View; icon: any; label: string }[] = [
  { view: "images", icon: ImageIcon, label: "Генерация изображений" },
  { view: "code", icon: Code2, label: "Программирование" },
  { view: "files", icon: FolderOpen, label: "Работа с файлами" },
  { view: "library", icon: Library, label: "Библиотека нейросетей" },
  { view: "monitor", icon: Cpu, label: "Мониторинг" },
  { view: "memory", icon: Brain, label: "Память" },
];

export function Sidebar() {
  const t = useT();
  const { sidebarCollapsed, toggleSidebar, view, setView, chats, chatId, setChat, loadChats, toast } = useStore();
  const [q, setQ] = useState("");

  useEffect(() => {
    const h = setTimeout(() => loadChats(q || undefined).catch(() => {}), q ? 250 : 0);
    return () => clearTimeout(h);
  }, [q, loadChats]);

  const newChat = () => { setChat(null); setView("chat"); };
  const del = async (id: string) => {
    await api(`/api/chats/${id}`, { method: "DELETE" });
    if (id === chatId) setChat(null);
    loadChats(q || undefined);
    toast("Чат удалён");
  };

  return (
    <aside className={`sidebar ${sidebarCollapsed ? "collapsed" : ""}`}>
      <div className="sb-head">
        <div className="logo grow">
          <div className="logo-mark"><Sparkles size={17} /></div>
          <span className="hide-collapsed">Neo<span className="ai">AI</span></span>
        </div>
        <button className="icon-btn hide-collapsed" onClick={toggleSidebar} title={t("Свернуть панель")}><PanelLeftClose size={18} /></button>
      </div>
      {sidebarCollapsed && (
        <div className="sb-section"><button className="sb-item" onClick={toggleSidebar} title="Развернуть"><PanelLeftOpen size={18} /></button></div>
      )}
      <div className="sb-section">
        <button className="sb-item primary" onClick={newChat} title={t("Новый чат")}>
          <MessageSquarePlus size={18} /><span className="hide-collapsed">{t("Новый чат")}</span>
        </button>
      </div>
      <div className="sb-search hide-collapsed">
        <Search size={15} />
        <input placeholder={t("Поиск по чатам")} value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="sb-section">
        {NAV.map((n) => (
          <button key={n.view} className={`sb-item ${view === n.view ? "active" : ""}`} onClick={() => setView(n.view)} title={t(n.label)}>
            <n.icon size={18} /><span className="hide-collapsed">{t(n.label)}</span>
          </button>
        ))}
      </div>
      <div className="sb-label hide-collapsed">{t("История")}</div>
      <div className="sb-history hide-collapsed">
        {chats.length === 0 && <div className="muted" style={{ padding: "6px 12px", fontSize: ".88em" }}>{q ? "Ничего не найдено" : "Пока нет чатов"}</div>}
        {chats.map((c) => (
          <div key={c.id} className={`sb-chat ${c.id === chatId && view === "chat" ? "active" : ""}`}
            onClick={() => { if (c.mode === "code") { useStore.setState({ chatId: c.id, view: "code" }); } else setChat(c.id); }}>
            {c.mode === "code" ? <Code2 size={14} /> : <MessageSquare size={14} />}
            <span title={c.title}>{c.title}</span>
            <button className="x" title="Удалить" onClick={(e) => { e.stopPropagation(); del(c.id); }}><Trash2 size={14} /></button>
          </div>
        ))}
      </div>
      {sidebarCollapsed && <div style={{ flex: 1 }} />}
      <div className="sb-foot">
        <button className={`sb-item ${view === "settings" ? "active" : ""}`} onClick={() => setView("settings")} title={t("Настройки")}>
          <Settings size={18} /><span className="hide-collapsed">{t("Настройки")}</span>
        </button>
      </div>
    </aside>
  );
}
