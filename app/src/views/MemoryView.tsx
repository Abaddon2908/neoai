import { useEffect, useState } from "react";
import { Check, Pencil, Plus, Trash2, X } from "lucide-react";
import { api } from "../api";
import { SettingRow, Toggle } from "../components/ui";
import { toast, useStore } from "../store";

export function MemoryView() {
  const { settings, patchSettings, bootstrap } = useStore();
  const cats: Record<string, string> = bootstrap?.memory_categories || {};
  const [items, setItems] = useState<any[]>([]);
  const [suggested, setSuggested] = useState<any[]>([]);
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("");
  const [edit, setEdit] = useState<{ id?: string; content: string; category: string } | null>(null);

  const load = async () => {
    const params = new URLSearchParams({ status: "active" });
    if (q) params.set("q", q);
    if (cat) params.set("category", cat);
    setItems(await api(`/api/memory?${params}`));
    setSuggested(await api("/api/memory?status=suggested"));
  };
  useEffect(() => { const h = setTimeout(load, 200); return () => clearTimeout(h); }, [q, cat]);

  async function save() {
    if (!edit?.content.trim()) return;
    if (edit.id) await api(`/api/memory/${edit.id}`, { method: "PATCH", body: { content: edit.content, category: edit.category } });
    else await api("/api/memory", { body: { content: edit.content, category: edit.category } });
    setEdit(null);
    load();
  }

  return (
    <div className="view"><div className="view-pad" style={{ maxWidth: 900 }}>
      <h1 className="view-title">Память</h1>
      <p className="view-sub">NeoAI запоминает только то, что вы разрешили: по фразе «Запомни…», по кнопке «Запомнить» или после подтверждения предложений. Всё хранится локально.</p>
      <div className="card" style={{ marginBottom: 18 }}>
        <SettingRow title="Использовать память" desc="Подставлять сохранённые сведения в контекст ответов">
          <Toggle on={!!settings?.memory?.enabled} onChange={(v) => patchSettings({ memory: { enabled: v } })} />
        </SettingRow>
        <SettingRow title="Предлагать новые записи" desc="ИИ предлагает факты для запоминания — они сохраняются только после вашего подтверждения">
          <Toggle on={!!settings?.memory?.auto_suggest} onChange={(v) => patchSettings({ memory: { auto_suggest: v } })} />
        </SettingRow>
      </div>
      {suggested.length > 0 && (
        <div className="card" style={{ marginBottom: 18, borderColor: "rgba(var(--accent-rgb),.35)" }}>
          <h3>Ожидают подтверждения</h3>
          {suggested.map((s) => (
            <div key={s.id} className="row" style={{ padding: "8px 0", borderBottom: "1px solid var(--line)" }}>
              <span className="badge">{cats[s.category] || s.category}</span><span className="grow">{s.content}</span>
              <button className="btn sm primary" onClick={async () => { await api(`/api/memory/${s.id}`, { method: "PATCH", body: { status: "active" } }); load(); }}><Check size={14} /> Запомнить</button>
              <button className="btn sm ghost" onClick={async () => { await api(`/api/memory/${s.id}`, { method: "DELETE" }); load(); }}><X size={14} /></button>
            </div>
          ))}
        </div>
      )}
      <div className="row" style={{ marginBottom: 12 }}>
        <input className="input grow" placeholder="Поиск в памяти…" value={q} onChange={(e) => setQ(e.target.value)} />
        <select className="select" style={{ width: 200 }} value={cat} onChange={(e) => setCat(e.target.value)}>
          <option value="">Все категории</option>{Object.entries(cats).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <button className="btn primary" onClick={() => setEdit({ content: "", category: "fact" })}><Plus size={15} /> Добавить</button>
      </div>
      {edit && (
        <div className="card fade-up" style={{ marginBottom: 12 }}>
          <textarea className="textarea" autoFocus value={edit.content} onChange={(e) => setEdit({ ...edit, content: e.target.value })} placeholder="Например: Я разрабатываю плагины для Paper 1.21 на Java 21" />
          <div className="row" style={{ marginTop: 8 }}>
            <select className="select" style={{ width: 220 }} value={edit.category} onChange={(e) => setEdit({ ...edit, category: e.target.value })}>
              {Object.entries(cats).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <div className="grow" />
            <button className="btn ghost" onClick={() => setEdit(null)}>Отмена</button>
            <button className="btn primary" onClick={save}>Сохранить</button>
          </div>
        </div>
      )}
      {items.length === 0 ? <div className="empty">Записей нет</div> : items.map((m) => (
        <div key={m.id} className="row" style={{ padding: "12px 4px", borderBottom: "1px solid var(--line)" }}>
          <span className="badge">{cats[m.category] || m.category}</span>
          <span className="grow">{m.content}</span>
          <span className="muted" style={{ fontSize: ".8em" }}>{new Date(m.updated_at * 1000).toLocaleDateString("ru")}</span>
          <button className="icon-btn" title="Изменить" onClick={() => setEdit({ id: m.id, content: m.content, category: m.category })}><Pencil size={15} /></button>
          <button className="icon-btn" title="Удалить" onClick={async () => { await api(`/api/memory/${m.id}`, { method: "DELETE" }); load(); }}><Trash2 size={15} /></button>
        </div>
      ))}
      <div style={{ marginTop: 24 }}>
        <button className="btn danger" onClick={async () => {
          if (!window.confirm("Удалить все записи памяти без возможности восстановления?")) return;
          await api("/api/memory", { method: "DELETE" }); toast("Память очищена", "success"); load();
        }}><Trash2 size={15} /> Очистить всю память</button>
      </div>
    </div></div>
  );
}
