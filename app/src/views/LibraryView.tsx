import { useEffect, useMemo, useState } from "react";
import { Download, FolderInput, Pause, Play, RefreshCw, Trash2, X, Zap } from "lucide-react";
import { api, fmtBytes, fmtMB, pickFile } from "../api";
import { Modal, Progress } from "../components/ui";
import { toast, useStore } from "../store";

const KIND_LABEL: Record<string, string> = { llm: "Языковая", vision: "Мультимодальная", embedding: "Эмбеддинги", image: "Изображения",
  lora: "LoRA", vae: "VAE", controlnet: "ControlNet", upscale: "Апскейл", stt: "Распознавание речи", tts: "Синтез речи", rembg: "Удаление фона" };

export function LibraryView() {
  const { downloads, loadInstalled, installed } = useStore();
  const [tab, setTab] = useState("catalog");
  const [catalog, setCatalog] = useState<any>(null);
  const [cat, setCat] = useState("");
  const [q, setQ] = useState("");
  const [detail, setDetail] = useState<any>(null);
  const [confirm, setConfirm] = useState<any>(null);
  const [updates, setUpdates] = useState<any[] | null>(null);

  const load = () => api("/api/models/catalog").then(setCatalog).catch((e) => toast(e.message, "error"));
  useEffect(() => { load(); loadInstalled(); }, []);
  useEffect(() => { load(); }, [Object.values(downloads).filter((d: any) => d.state === "done").length]);

  const items = useMemo(() => (catalog?.items || []).filter((i: any) =>
    (!cat || i.categories.includes(cat)) && (!q || `${i.name} ${i.description}`.toLowerCase().includes(q.toLowerCase()))), [catalog, cat, q]);
  const jobs = Object.values(downloads).filter((j: any) => j.state !== "cancelled");

  async function download(entry: any, confirmed = false) {
    try {
      const r = await api("/api/models/download", { body: { entry_id: entry.id, confirmed } });
      if (r.needs_confirmation) { setConfirm({ entry, plan: r }); return; }
      toast(`Загрузка «${entry.name}» начата`);
      setConfirm(null);
      setTab("downloads");
    } catch (e: any) { toast(e.message, "error"); }
  }

  return (
    <div className="view"><div className="view-pad">
      <h1 className="view-title">Библиотека нейросетей</h1>
      <p className="view-sub">Модели скачиваются напрямую из Hugging Face и официальных репозиториев, с проверкой SHA-256.</p>
      <div className="tabs">
        {[["catalog", "Каталог"], ["installed", `Установленные (${installed.length})`], ["downloads", `Загрузки${jobs.length ? ` (${jobs.length})` : ""}`], ["import", "Импорт"], ["updates", "Обновления"]].map(([k, l]) =>
          <button key={k} className={`tab ${tab === k ? "active" : ""}`} onClick={() => setTab(k)}>{l}</button>)}
      </div>

      {tab === "catalog" && catalog && (<>
        <div className="row" style={{ marginBottom: 14 }}>
          <input className="input grow" placeholder="Поиск модели…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="chips" style={{ marginBottom: 18 }}>
          <button className={`chip ${!cat ? "active" : ""}`} onClick={() => setCat("")}>Все</button>
          {Object.entries(catalog.categories).map(([k, v]: any) => <button key={k} className={`chip ${cat === k ? "active" : ""}`} onClick={() => setCat(k)}>{v}</button>)}
        </div>
        <div className="model-grid">
          {items.map((i: any) => (
            <div key={i.id} className="card model-card">
              <div className="mc-title" onClick={() => setDetail(i)} title={i.name}>{i.name}</div>
              <span className={`compat ${i.compat.level}`}><span className="dot" />{i.compat.label}</span>
              <div className="mc-desc">{i.description}</div>
              <div className="mc-meta">
                <span className="badge">{KIND_LABEL[i.kind]}</span><span className="badge">{i.params}</span>
                <span className="badge">{i.quant}</span><span className="badge">≈{fmtMB(i.approx_size_mb)}</span>
              </div>
              {i.job && i.job.state !== "done" ? (
                <div className="mc-actions" style={{ flexDirection: "column", alignItems: "stretch", gap: 4 }}>
                  <Progress value={i.job.progress} /><div className="hint">{stateLabel(i.job)}</div>
                </div>
              ) : (
                <div className="mc-actions">
                  {i.installed ? <span className="badge ok">Установлена</span> : <button className="btn primary sm" onClick={() => download(i)}><Download size={14} /> Скачать</button>}
                  <button className="btn ghost sm" onClick={() => setDetail(i)}>Подробнее</button>
                </div>
              )}
            </div>
          ))}
        </div>
      </>)}

      {tab === "installed" && <Installed />}
      {tab === "downloads" && (
        jobs.length === 0 ? <div className="empty">Активных загрузок нет</div> : jobs.map((j: any) => (
          <div key={j.id} className="card" style={{ marginBottom: 10 }}>
            <div className="row"><b className="grow">{j.name}</b><span className={`badge ${j.state === "done" ? "ok" : j.state === "error" ? "err" : ""}`}>{stateLabel(j)}</span>
              {(j.state === "downloading" || j.state === "queued") && <button className="icon-btn" title="Пауза" onClick={() => api(`/api/downloads/${j.id}/pause`, { method: "POST" })}><Pause size={16} /></button>}
              {(j.state === "paused" || j.state === "error") && <button className="icon-btn" title="Продолжить" onClick={() => api(`/api/downloads/${j.id}/resume`, { method: "POST" })}><Play size={16} /></button>}
              {j.state !== "done" && <button className="icon-btn" title="Отменить" onClick={() => api(`/api/downloads/${j.id}/cancel`, { method: "POST" }).then(() => useStore.setState({ downloads: Object.fromEntries(Object.entries(useStore.getState().downloads).filter(([k]) => k !== j.id)) }))}><X size={16} /></button>}
            </div>
            <div style={{ margin: "10px 0 6px" }}><Progress value={j.progress} /></div>
            <div className="row muted" style={{ fontSize: ".85em" }}>
              <span>{fmtBytes(j.downloaded)} из {fmtBytes(j.total)}</span>
              {j.speed_bps > 0 && <span>· {fmtBytes(j.speed_bps)}/с</span>}
              {j.eta_s && <span>· осталось ≈{Math.ceil(j.eta_s / 60)} мин</span>}
            </div>
            {j.error && <div style={{ color: "var(--err)", marginTop: 6, fontSize: ".9em" }}>{j.error}</div>}
          </div>
        ))
      )}
      {tab === "import" && <ImportModel />}
      {tab === "updates" && (
        <div>
          <button className="btn" onClick={async () => { setUpdates(null); try { setUpdates(await api("/api/models/updates")); } catch (e: any) { toast(e.message, "error"); } }}><RefreshCw size={15} /> Проверить обновления моделей</button>
          {updates && (updates.length === 0 ? <div className="empty">Нет моделей из каталога для проверки</div> : (
            <table className="t" style={{ marginTop: 14 }}><tbody>
              {updates.map((u) => <tr key={u.id}><td>{u.name}</td><td>{u.status === "update" ? <span className="badge partial">Доступно обновление</span> : u.status === "current" ? <span className="badge ok">Актуальна</span> : <span className="badge err">{u.error}</span>}</td></tr>)}
            </tbody></table>))}
          <p className="hint" style={{ marginTop: 12 }}>Модели не обновляются автоматически, чтобы не нарушить работу. Для обновления удалите модель и скачайте её снова.</p>
        </div>
      )}

      {detail && (
        <Modal title={detail.name} onClose={() => setDetail(null)}>
          <p className="muted">{detail.description}</p>
          <table className="t"><tbody>
            {[["Назначение", detail.purpose], ["Версия", detail.version], ["Параметры", detail.params], ["Формат", detail.format], ["Квантование", detail.quant],
              ["Размер файла", `≈${fmtMB(detail.approx_size_mb)} (точный — при скачивании)`], ["Видеопамять", detail.min_vram_mb ? `от ≈${fmtMB(detail.min_vram_mb)} для работы целиком на GPU` : "не требуется"],
              ["Рекомендуемая RAM", fmtMB(detail.rec_ram_mb)], ["Контекст", detail.context ? `${detail.context.toLocaleString("ru")} токенов` : "—"],
              ["Языки", detail.languages?.join(", ")], ["Лицензия", detail.license], ["Движок", detail.engine],
              ["Источник", detail.source.repo || detail.source.files?.[0]?.url], ["Совместимость", detail.compat.label]].map(([k, v]) =>
              <tr key={k as string}><td className="muted">{k}</td><td>{v || "—"}</td></tr>)}
          </tbody></table>
          {!detail.installed && <button className="btn primary" style={{ marginTop: 14 }} onClick={() => { download(detail); setDetail(null); }}><Download size={15} /> Скачать</button>}
        </Modal>
      )}
      {confirm && (
        <Modal title="Подтвердите загрузку" onClose={() => setConfirm(null)}>
          <p>Модель «{confirm.entry.name}» весит <b>{fmtMB(confirm.plan.total_mb)}</b>. Свободно на диске: {fmtMB(confirm.plan.disk_free_mb)}.</p>
          {!confirm.plan.enough_space && <p style={{ color: "var(--err)" }}>Недостаточно места на диске.</p>}
          <ul className="muted">{confirm.plan.files.map((f: any) => <li key={f.rel}>{f.rel} — {fmtBytes(f.size)}</li>)}</ul>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button className="btn ghost" onClick={() => setConfirm(null)}>Отмена</button>
            <button className="btn primary" disabled={!confirm.plan.enough_space} onClick={() => download(confirm.entry, true)}>Скачать</button>
          </div>
        </Modal>
      )}
    </div></div>
  );
}

function stateLabel(j: any) {
  const p = j.progress != null ? ` ${Math.round(j.progress * 100)}%` : "";
  return ({ queued: "В очереди", downloading: `Загрузка${p}`, paused: `Пауза${p}`, verifying: "Проверка SHA-256…", done: "Готово", error: "Ошибка" } as any)[j.state] || j.state;
}

function Installed() {
  const { installed, loadInstalled, llmStatus } = useStore();
  const [plan, setPlan] = useState<any>(null);
  const del = async (m: any) => {
    if (!window.confirm(`Удалить модель «${m.name}»${m.meta?.linked ? " из списка (файл останется на диске)" : " и её файлы"}?`)) return;
    try { await api(`/api/models/${m.id}`, { method: "DELETE" }); loadInstalled(); toast("Модель удалена", "success"); } catch (e: any) { toast(e.message, "error"); }
  };
  if (installed.length === 0) return <div className="empty">Модели не установлены</div>;
  return (
    <>
      <table className="t">
        <thead><tr><th>Модель</th><th>Тип</th><th>Размер</th><th>Состояние</th><th></th></tr></thead>
        <tbody>
          {installed.map((m) => (
            <tr key={m.id}>
              <td>{m.name}{m.meta?.warning && <div className="hint" style={{ color: "var(--warn)" }}>{m.meta.warning}</div>}</td>
              <td>{KIND_LABEL[m.kind] || m.kind}{m.meta?.mmproj ? " + зрение" : ""}</td>
              <td>{fmtBytes(m.size_bytes)}</td>
              <td>{!m.present ? <span className="badge err">файл не найден</span> : llmStatus?.model_id === m.id && llmStatus?.loaded ? <span className="badge ok">загружена</span> : <span className="badge">готова</span>}</td>
              <td style={{ whiteSpace: "nowrap" }}>
                {(m.kind === "llm" || m.kind === "vision") && m.engine !== "ollama" && <>
                  <button className="icon-btn" title="Параметры запуска на этом ПК" onClick={async () => setPlan({ m, ...(await api(`/api/models/${m.id}/plan`)) })}><Zap size={15} /></button>
                  <button className="btn ghost sm" onClick={() => api("/api/llm/load", { body: { model_id: m.id } }).then(() => toast(`«${m.name}» загружена`, "success")).catch((e) => toast(e.message, "error"))}>Загрузить</button>
                </>}
                {m.engine !== "ollama" && <button className="icon-btn" title="Удалить" onClick={() => del(m)}><Trash2 size={15} /></button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {plan && (
        <Modal title={`Параметры: ${plan.m.name}`} onClose={() => setPlan(null)}>
          <table className="t"><tbody>
            <tr><td className="muted">Архитектура</td><td>{plan.meta.architecture}, {plan.meta.n_layers} слоёв, {plan.meta.file_type}</td></tr>
            <tr><td className="muted">Устройство</td><td>{plan.params.device}</td></tr>
            <tr><td className="muted">Слоёв на GPU</td><td>{Math.min(plan.params.n_gpu_layers, plan.params.n_layers_total)} из {plan.params.n_layers_total}</td></tr>
            <tr><td className="muted">Контекст</td><td>{plan.params.ctx_size}</td></tr>
            <tr><td className="muted">KV-кэш</td><td>{plan.params.kv_cache_type}</td></tr>
            <tr><td className="muted">Пакет</td><td>{plan.params.batch_size} / {plan.params.ubatch_size}</td></tr>
            <tr><td className="muted">Потоки CPU</td><td>{plan.params.threads}</td></tr>
            <tr><td className="muted">Оценка VRAM / RAM</td><td>≈{fmtMB(plan.params.est_vram_mb)} / ≈{fmtMB(plan.params.est_ram_mb)}</td></tr>
          </tbody></table>
          <div className="hint" style={{ marginTop: 10 }}>{plan.params.notes.join(" · ")}</div>
        </Modal>
      )}
    </>
  );
}

function ImportModel() {
  const { loadInstalled } = useStore();
  const [path, setPath] = useState("");
  const [kind, setKind] = useState("");
  const [mmproj, setMmproj] = useState("");
  const [copy, setCopy] = useState(false);
  const [busy, setBusy] = useState(false);
  return (
    <div className="card" style={{ maxWidth: 640 }}>
      <h3>Импорт модели с компьютера</h3>
      <p className="muted" style={{ marginTop: 0 }}>GGUF (llama.cpp), safetensors (checkpoint, LoRA, VAE, ControlNet), ONNX (Piper). Формат проверяется перед добавлением; исполняемые файлы не принимаются.</p>
      <div className="field"><label>Файл модели</label>
        <div className="row"><input className="input grow" value={path} onChange={(e) => setPath(e.target.value)} placeholder="C:\Models\model.gguf" />
          <button className="btn" onClick={async () => { const p = await pickFile("Выберите файл модели", ["gguf", "safetensors", "onnx", "ckpt", "pt", "pth"]); if (p) setPath(p); }}><FolderInput size={15} /> Обзор</button></div>
      </div>
      <div className="field"><label>Тип</label>
        <select className="select" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">Определить автоматически</option>
          {Object.entries(KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select></div>
      <div className="field"><label>Проектор изображений (mmproj, для мультимодальных GGUF) — необязательно</label>
        <div className="row"><input className="input grow" value={mmproj} onChange={(e) => setMmproj(e.target.value)} />
          <button className="btn" onClick={async () => { const p = await pickFile("Выберите mmproj", ["gguf"]); if (p) setMmproj(p); }}>Обзор</button></div></div>
      <label className="row" style={{ marginBottom: 14 }}><input type="checkbox" checked={copy} onChange={(e) => setCopy(e.target.checked)} /> Скопировать в папку моделей NeoAI (иначе — использовать файл на месте)</label>
      <button className="btn primary" disabled={!path || busy} onClick={async () => {
        setBusy(true);
        try { const m = await api("/api/models/import", { body: { path, kind: kind || undefined, mmproj: mmproj || undefined, copy } }); toast(`Модель «${m.name}» добавлена`, "success"); setPath(""); setMmproj(""); loadInstalled(); }
        catch (e: any) { toast(e.message, "error"); }
        setBusy(false);
      }}>{busy ? <span className="spinner" /> : null} Импортировать</button>
    </div>
  );
}
