import { useEffect, useRef, useState } from "react";
import { FileText, MessageSquare, Search, Trash2, Upload } from "lucide-react";
import { api, fmtBytes, uploadFile } from "../api";
import { Modal } from "../components/ui";
import { toast, useStore } from "../store";

const KINDS: Record<string, string> = { pdf: "PDF", docx: "DOCX", xlsx: "XLSX", zip: "Архив", code: "Код", text: "Текст", image: "Изображение" };

export function FilesView() {
  const [docs, setDocs] = useState<any[]>([]);
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<any[] | null>(null);
  const [busy, setBusy] = useState(0);
  const [preview, setPreview] = useState<any>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const load = () => api("/api/documents").then(setDocs);
  useEffect(() => { load(); }, []);

  async function add(files: FileList | File[]) {
    for (const f of Array.from(files)) {
      setBusy((n) => n + 1);
      try {
        const r = await uploadFile(f);
        if (r.type === "image") toast(`${f.name}: изображения анализируются в чате мультимодальной моделью`, "info");
        else toast(`${f.name}: ${r.chunks} фрагм. проиндексировано`, "success");
      } catch (e: any) { toast(`${f.name}: ${e.message}`, "error"); }
      setBusy((n) => n - 1);
    }
    load();
  }

  async function search() {
    if (!q.trim()) { setHits(null); return; }
    try { setHits(await api("/api/documents/search", { body: { query: q, k: 15 } })); } catch (e: any) { toast(e.message, "error"); }
  }

  async function discuss(d: any) {
    const chat = await api("/api/chats", { body: { title: `Документ: ${d.name}` } });
    await useStore.getState().loadChats();
    useStore.setState({ chatId: chat.id, view: "chat" });
    sessionStorage.setItem(`pending_attach_${chat.id}`, JSON.stringify({ type: "document", name: d.name, doc_id: d.id, chunks: d.chunks }));
    toast("Документ прикреплён к новому чату — задайте вопрос");
  }

  return (
    <div className="view" onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); add(e.dataTransfer.files); }}>
      <div className="view-pad">
        <h1 className="view-title">Работа с файлами</h1>
        <p className="view-sub">PDF, DOCX, TXT, Markdown, JSON, YAML, XML, CSV, XLSX, код, ZIP и логи анализируются локально. Большие документы разбиваются на фрагменты и ищутся через RAG — в контекст модели попадает только нужное.</p>
        <input ref={inputRef} type="file" multiple hidden onChange={(e) => { e.target.files && add(e.target.files); e.target.value = ""; }} />
        <div className="drop" onClick={() => inputRef.current?.click()} style={{ marginBottom: 20 }}>
          <Upload size={22} /><div>Перетащите файлы сюда или нажмите для выбора</div>
          {busy > 0 && <div className="row" style={{ justifyContent: "center", marginTop: 8 }}><span className="spinner" /> Обработка ({busy})…</div>}
        </div>
        <div className="row" style={{ marginBottom: 16 }}>
          <input className="input grow" placeholder="Поиск по содержимому всех документов…" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && search()} />
          <button className="btn" onClick={search}><Search size={15} /> Найти</button>
        </div>
        {hits && (
          <div className="card" style={{ marginBottom: 20 }}>
            <h3>Найдено фрагментов: {hits.length}</h3>
            {hits.map((h) => (
              <div key={h.id} style={{ padding: "10px 0", borderBottom: "1px solid var(--line)" }}>
                <div className="row"><b>{h.name}</b>{h.location && <span className="badge">{h.location}</span>}</div>
                <div className="muted" style={{ whiteSpace: "pre-wrap", fontSize: ".9em", maxHeight: 120, overflow: "hidden" }}>{h.text}</div>
              </div>
            ))}
          </div>
        )}
        {docs.length === 0 ? <div className="empty">Документов пока нет</div> : (
          <table className="t">
            <thead><tr><th>Файл</th><th>Тип</th><th>Размер</th><th>Текст</th><th>Индекс</th><th></th></tr></thead>
            <tbody>
              {docs.map((d) => (
                <tr key={d.id}>
                  <td><a href="#" onClick={async (e) => { e.preventDefault(); setPreview(await api(`/api/documents/${d.id}/preview`)); }}><FileText size={14} /> {d.name}</a></td>
                  <td>{KINDS[d.kind] || d.kind}</td>
                  <td>{fmtBytes(d.size)}</td>
                  <td>{d.chars.toLocaleString("ru")} симв.</td>
                  <td>{d.chunks} фрагм. {d.embedded ? <span className="badge ok">векторы</span> : <span className="badge" title="Векторный индекс строится, если установлена модель эмбеддингов">полнотекст</span>}</td>
                  <td style={{ whiteSpace: "nowrap" }}>
                    <button className="icon-btn" title="Обсудить в чате" onClick={() => discuss(d)}><MessageSquare size={15} /></button>
                    <button className="icon-btn" title="Удалить" onClick={async () => { await api(`/api/documents/${d.id}`, { method: "DELETE" }); load(); }}><Trash2 size={15} /></button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {preview && (
        <Modal title={preview.name} onClose={() => setPreview(null)} wide>
          <div className="muted" style={{ marginBottom: 8 }}>{preview.chars.toLocaleString("ru")} символов · {preview.chunks} фрагментов (показано начало)</div>
          <pre className="terminal mono" style={{ maxHeight: "60vh", background: "var(--code-bg)", color: "var(--text)" }}>{preview.preview}</pre>
        </Modal>
      )}
    </div>
  );
}
