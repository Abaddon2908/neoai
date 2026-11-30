import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUp, Brain, Check, ChevronDown, Copy, FileText, Globe, Image as ImageIcon, Mic, Paperclip, Pencil,
  RotateCcw, Sparkles, Square, Volume2, X, Headphones, BookmarkPlus, Terminal as TermIcon } from "lucide-react";
import { api, fileUrl, stream, uploadFile } from "../api";
import { useT } from "../i18n";
import { toast, useStore } from "../store";
import { Recorder, speak, stopSpeaking, transcribe } from "../voice";
import { Markdown } from "./Markdown";
import { Diff, Lightbox } from "./ui";

interface Live {
  text: string; reasoning: string; status: string; task?: string; model?: string; selection?: string;
  sources?: any[]; tools: any[]; terminal: string; actions: any[]; imageProgress?: any; notices: string[];
}
const emptyLive = (): Live => ({ text: "", reasoning: "", status: "", tools: [], terminal: "", actions: [], notices: [] });

const SUGGESTIONS = [
  { t: "Объясни простыми словами", d: "как работает квантование моделей Q4", text: "Объясни простыми словами, как работает квантование моделей Q4 и почему оно экономит видеопамять" },
  { t: "Напиши код", d: "Fabric-мод с новой командой /home", text: "Напиши Fabric-мод для Minecraft 1.21 с командой /home, которая сохраняет и телепортирует игрока домой" },
  { t: "Нарисуй", d: "уютный киберпанк-город в дождь", text: "Нарисуй уютный киберпанк-город ночью под дождём, неоновые вывески" },
  { t: "Реши задачу", d: "с подробным рассуждением", text: "Реши задачу: поезд проехал 240 км за 3 часа, а обратно — за 4. Какова средняя скорость за весь путь? Объясни шаги." },
];

export function ChatPanel({ chatId, mode = "chat", onCreated, compact }: { chatId: string | null; mode?: string; onCreated?: (id: string) => void; compact?: boolean }) {
  const t = useT();
  const { installed, settings, loadChats, patchSettings } = useStore();
  const [messages, setMessages] = useState<any[]>([]);
  const live: Live | null = useStore((s) => (chatId ? s.lives[chatId] : undefined)) || null;
  const busy = !!live;
  const tick = useStore((s) => (chatId ? s.ticks[chatId] || 0 : 0));
  const [text, setText] = useState("");
  const [attachments, setAttachments] = useState<any[]>([]);
  const [uploading, setUploading] = useState(0);
  const chatModels = useStore((s) => s.chatModels);
  const setChatModel = useStore((s) => s.setChatModel);
  // модель запоминается для каждого чата; для нового чата — последняя выбранная, иначе модель по умолчанию
  const model = chatModels[chatId || "__new"] ?? chatModels["__new"] ?? settings?.default_model ?? "auto";
  const setModel = (m: string) => {
    setChatModel(chatId, m);
    if (!chatId) setChatModel(null, m);
  };
  const [web, setWeb] = useState(false);
  const [deep, setDeep] = useState(false);
  const [menu, setMenu] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [recording, setRecording] = useState(false);
  const [voiceMode, setVoiceMode] = useState(false);
  const [lightbox, setLightbox] = useState<string | null>(null);
  const recRef = useRef<Recorder | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const imgRef = useRef<HTMLInputElement>(null);
  const stick = useRef(true);
  const menuRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!menu) return;
    const close = (e: MouseEvent) => { if (!menuRef.current?.contains(e.target as Node)) setMenu(false); };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setMenu(false);
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", esc); };
  }, [menu]);
  const voiceModeRef = useRef(false);
  voiceModeRef.current = voiceMode;

  const createdRef = useRef<string | null>(null);
  const loadFor = async (id: string | null) => {
    if (!id) { setMessages([]); return; }
    setMessages(await api(`/api/chats/${id}/messages`));
  };
  const load = useCallback(() => loadFor(chatId), [chatId]);
  useEffect(() => {
    // сообщения перечитываются при смене чата и после завершения генерации (tick);
    // идущая генерация хранится в общем состоянии и не сбрасывается
    load().catch((e) => toast(e.message, "error"));
    // документ, прикреплённый из раздела «Работа с файлами»
    const key = chatId ? `pending_attach_${chatId}` : "";
    const pending = key && sessionStorage.getItem(key);
    if (pending) { setAttachments([JSON.parse(pending)]); sessionStorage.removeItem(key); }
  }, [load, tick]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [messages, live]);

  useEffect(() => {
    const ta = taRef.current;
    if (ta) { ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 240) + "px"; }
  }, [text]);

  // горячая клавиша голосового ввода
  useEffect(() => {
    const combo = (settings?.voice?.hotkey_record || "Ctrl+Shift+Space").toLowerCase().split("+");
    const h = (e: KeyboardEvent) => {
      const key = combo[combo.length - 1];
      const k = e.key === " " ? "space" : e.key.toLowerCase();
      if (k === key && e.ctrlKey === combo.includes("ctrl") && e.shiftKey === combo.includes("shift") && e.altKey === combo.includes("alt")) {
        e.preventDefault();
        toggleRecord();
      }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  });

  const llms = installed.filter((m) => m.kind === "llm" || m.kind === "vision");

  async function ensureChat(): Promise<string> {
    if (chatId) return chatId;
    const c = await api("/api/chats", { body: { mode } });
    createdRef.current = c.id;
    setChatModel(c.id, model);  // новый чат продолжает работать с выбранной моделью
    onCreated?.(c.id);
    return c.id;
  }

  async function send(opts: { regenerate?: boolean; editId?: string; overrideText?: string } = {}) {
    const msgText = (opts.overrideText ?? text).trim();
    if (busy || (!msgText && !opts.regenerate && attachments.length === 0)) return;
    const id = await ensureChat();
    const atts = attachments;
    if (!opts.regenerate && !opts.editId) { setText(""); setAttachments([]); }
    const S = useStore.getState;
    stick.current = true;
    const l = emptyLive();
    S().setLive(id, { ...l });
    const ctrl = new AbortController();
    S().setAbort(id, ctrl);
    let finalText = "";
    // обновление интерфейса не чаще ~12 раз в секунду: длинные ответы не тормозят рендер Markdown
    let scheduled = 0;
    const flush = () => { scheduled = 0; S().setLive(id, { ...l }); };
    const schedule = () => { if (!scheduled) scheduled = window.setTimeout(flush, 80); };
    try {
      await stream(`/api/chats/${id}/send`, {
        text: msgText, model, web, deep, attachments: atts, regenerate: !!opts.regenerate, edit_message_id: opts.editId,
      }, (ev) => {
        switch (ev.type) {
          case "user_saved": setMessages((m) => (m.some((x) => x.id === ev.message.id) ? m : [...m, ev.message])); break;
          case "title": loadChats(); break;
          case "task": l.task = ev.label; break;
          case "model": l.model = ev.name; l.selection = ev.selection; break;
          case "status": l.status = ev.message; break;
          case "notice": l.notices = [...l.notices, ev.message]; break;
          case "sources": l.sources = ev.sources; break;
          case "delta": l.text += ev.text; l.status = ""; break;
          case "reasoning": l.reasoning += ev.text; l.status = ""; break;
          case "tool": l.tools = [...l.tools, ev]; l.status = `Инструмент: ${ev.name}`; break;
          case "action_request": l.actions = [...l.actions, ev.action]; break;
          case "action_result": l.actions = l.actions.map((a) => (a.id === ev.id ? { ...a, resolved: ev.approved ? "approved" : "denied" } : a)); break;
          case "terminal": l.terminal += ev.text; break;
          case "terminal_done": l.terminal += `\n[код выхода ${ev.exit_code}, ${ev.duration_s} с]\n`; break;
          case "file_written": toast(`Файл сохранён: ${ev.path}`, "success"); break;
          case "image_progress": l.imageProgress = { ...(l.imageProgress || {}), ...ev }; break;
          case "memory_saved": toast(`Запомнено: ${ev.item.content}`, "success"); break;
          case "memory_suggestion": toast(`Предложение для памяти: «${ev.item.content}» — подтвердите в разделе «Память»`); break;
          case "error": toast(ev.message, "error"); break;
          case "done": if (ev.message) finalText = ev.message.content; break;
        }
        schedule();
      }, ctrl.signal);
    } catch (e: any) {
      if (e.name !== "AbortError") toast(e.message, "error");
    } finally {
      clearTimeout(scheduled);
      S().setAbort(id, null);
      S().setLive(id, null);
      S().bumpTick(id);  // открытое окно этого чата (если оно сейчас показано) перечитает сообщения
      loadChats();
      if (finalText && (settings?.voice?.auto_speak || voiceModeRef.current)) {
        try {
          await speak(finalText);
        } catch (e: any) { toast(e.message, "error"); }
        if (voiceModeRef.current) startRecord(true);
      }
    }
  }

  async function stop() {
    if (chatId) await api(`/api/chats/${chatId}/stop`, { method: "POST" }).catch(() => {});
    if (chatId) useStore.getState().aborts[chatId]?.abort();
  }

  async function addFiles(files: FileList | File[]) {
    for (const f of Array.from(files)) {
      setUploading((n) => n + 1);
      try {
        const r = await uploadFile(f);
        if (r.type === "image") r.preview = URL.createObjectURL(f);
        setAttachments((a) => [...a, r]);
      } catch (e: any) {
        toast(`${f.name}: ${e.message}`, "error");
      } finally {
        setUploading((n) => n - 1);
      }
    }
  }

  async function startRecord(auto = false) {
    try {
      const r = new Recorder();
      recRef.current = r;
      await r.start(auto || voiceModeRef.current ? { onSilence: () => finishRecord(true) } : {});
      setRecording(true);
    } catch (e: any) {
      toast("Нет доступа к микрофону: " + e.message, "error");
      setVoiceMode(false);
    }
  }

  async function finishRecord(autoSend = false) {
    const r = recRef.current;
    if (!r) return;
    recRef.current = null;
    setRecording(false);
    const blob = await r.stop();
    if (blob.size < 2000) { if (voiceModeRef.current) startRecord(true); return; }
    try {
      const tx = await transcribe(blob);
      if (!tx) { toast("Речь не распознана"); if (voiceModeRef.current) startRecord(true); return; }
      if (autoSend || voiceModeRef.current) await send({ overrideText: tx });
      else setText((v) => (v ? v + " " : "") + tx);
    } catch (e: any) {
      toast(e.message, "error");
      setVoiceMode(false);
    }
  }

  function toggleRecord() {
    if (recording) finishRecord(false);
    else startRecord(false);
  }

  function toggleVoiceMode() {
    if (voiceMode) {
      setVoiceMode(false);
      stopSpeaking();
      if (recording) { recRef.current?.stop(); recRef.current = null; setRecording(false); }
    } else {
      setVoiceMode(true);
      voiceModeRef.current = true;
      startRecord(true);
    }
  }

  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");
  // выбранная модель могла быть удалена — тогда сервер работает в режиме «Авто», так и показываем
  const currentModelName = model === "auto" ? "Авто" : llms.find((m) => m.id === model)?.name || (llms.length ? "Авто" : model);

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", minHeight: 0 }}
      onDragOver={(e) => e.preventDefault()} onDrop={(e) => { e.preventDefault(); if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files); }}>
      <div className="chat-scroll" ref={scrollRef} onScroll={(e) => {
        const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
      }}>
        {messages.length === 0 && !live && !compact && (
          <div className="welcome fade-up">
            <h1>Чем помочь?</h1>
            <p>Всё работает локально на вашем компьютере — без подписок и ограничений.</p>
            <div className="suggestions">
              {SUGGESTIONS.map((s) => (
                <div key={s.t} className="suggestion" onClick={() => { setText(s.text); taRef.current?.focus(); }}>
                  <b>{s.t}</b><span>{s.d}</span>
                </div>
              ))}
            </div>
          </div>
        )}
        {messages.length === 0 && !live && compact && (
          <div className="empty">Опишите задачу: ИИ изучит проект, предложит изменения (с предпросмотром) и сможет запускать сборку и тесты после вашего подтверждения.</div>
        )}
        <div className="chat-inner">
          {messages.map((m) => (
            <MessageView key={m.id} m={m} isLastAssistant={m.id === lastAssistant?.id} busy={busy}
              editing={editing === m.id} setEditing={setEditing} onLightbox={setLightbox}
              onEdit={(newText: string) => { setEditing(null); setMessages((ms) => ms.slice(0, ms.findIndex((x) => x.id === m.id) + 1)); send({ editId: m.id, overrideText: newText }); }}
              onRegenerate={() => { setMessages((ms) => ms.filter((x) => x.id !== m.id)); send({ regenerate: true }); }} />
          ))}
          {live && <LiveView live={live} onLightbox={setLightbox} />}
        </div>
      </div>

      <div className="composer-wrap">
        <div className="composer">
          {(attachments.length > 0 || uploading > 0) && (
            <div className="attach-row" style={{ justifyContent: "flex-start", marginBottom: 8 }}>
              {attachments.map((a, i) => (
                <div className="attach" key={i}>
                  {a.type === "image" ? <img src={a.preview || fileUrl(`/api/uploads/file?path=${encodeURIComponent(a.path)}`)} alt="" /> : <FileText size={18} />}
                  <div className="grow"><div className="n">{a.name}</div>
                    <div className="muted" style={{ fontSize: ".85em" }}>{a.type === "document" ? `${a.chunks} фрагм.` : "изображение"}</div></div>
                  <button className="icon-btn" style={{ width: 24, height: 24 }} onClick={() => setAttachments((x) => x.filter((_, j) => j !== i))}><X size={14} /></button>
                </div>
              ))}
              {uploading > 0 && <div className="attach"><span className="spinner" /> Обработка файла…</div>}
            </div>
          )}
          <textarea ref={taRef} rows={1} value={text} placeholder={recording ? "Говорите… (нажмите микрофон ещё раз, чтобы закончить)" : t("Сообщение NeoAI…")}
            onChange={(e) => setText(e.target.value)}
            onPaste={(e) => { const f = Array.from(e.clipboardData.files); if (f.length) { e.preventDefault(); addFiles(f); } }}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
          <div className="tools">
            <input ref={fileRef} type="file" multiple hidden onChange={(e) => { e.target.files && addFiles(e.target.files); e.target.value = ""; }} />
            <input ref={imgRef} type="file" accept="image/*" multiple hidden onChange={(e) => { e.target.files && addFiles(e.target.files); e.target.value = ""; }} />
            <button className="icon-btn" title="Прикрепить файл (PDF, DOCX, XLSX, код, ZIP…)" onClick={() => fileRef.current?.click()}><Paperclip size={18} /></button>
            <button className="icon-btn" title="Прикрепить изображение" onClick={() => imgRef.current?.click()}><ImageIcon size={18} /></button>
            <div style={{ position: "relative" }} ref={menuRef}>
              <button className="pill" onClick={() => setMenu(!menu)} title="Выбор модели">
                <Sparkles size={14} /> <span className="lbl">{currentModelName}</span> <ChevronDown size={14} />
              </button>
              {menu && (
                <div className="model-menu">
                  <div className={`model-opt ${model === "auto" ? "active" : ""}`} onClick={() => { setModel("auto"); setMenu(false); }}>
                    <div>Авто</div><div className="s">NeoAI сам выбирает модель под задачу</div>
                  </div>
                  {llms.map((m) => (
                    <div key={m.id} className={`model-opt ${model === m.id ? "active" : ""}`} onClick={() => { setModel(m.id); setMenu(false); }}>
                      <div>{m.name}</div>
                      <div className="s">{m.kind === "vision" ? "текст + изображения" : m.engine === "ollama" ? "Ollama" : "текст"}</div>
                    </div>
                  ))}
                  {llms.length === 0 && <div className="model-opt s">Модели не установлены — откройте «Библиотеку нейросетей»</div>}
                  <div className="menu-foot">
                    <div className="model-opt" onClick={() => { patchSettings({ default_model: model }); setMenu(false); toast("Модель по умолчанию сохранена", "success"); }}>
                      Использовать по умолчанию
                    </div>
                  </div>
                </div>
              )}
            </div>
            <button className={`pill ${web ? "on" : ""}`} onClick={() => {
              if (!web && !settings?.internet?.enabled) { toast("Интернет-доступ выключен. Включите его в «Настройки → Интернет».", "warning"); return; }
              setWeb(!web);
            }} title="Поиск в интернете"><Globe size={14} /> <span className="lbl">{t("Интернет")}</span></button>
            <button className={`pill ${deep ? "on" : ""}`} onClick={() => setDeep(!deep)} title="Углублённый анализ: рассуждения, больше контекста и источников"><Brain size={14} /> <span className="lbl">{t("Анализ")}</span></button>
            <div className="grow" />
            <button className={`icon-btn ${voiceMode ? "on" : ""}`} title="Голосовой режим общения" onClick={toggleVoiceMode}><Headphones size={18} /></button>
            <button className={`icon-btn ${recording ? "on recording" : ""}`} title={`Голосовой ввод (${settings?.voice?.hotkey_record || "Ctrl+Shift+Space"})`} onClick={toggleRecord}><Mic size={18} /></button>
            {busy ? (
              <button className="send-btn" title={t("Остановить")} onClick={stop}><Square size={14} fill="white" /></button>
            ) : (
              <button className="send-btn" title={t("Отправить")} disabled={!text.trim() && attachments.length === 0} onClick={() => send()}><ArrowUp size={18} /></button>
            )}
          </div>
        </div>
      </div>
      {lightbox && <Lightbox src={lightbox} onClose={() => setLightbox(null)} />}
    </div>
  );
}

function MessageView({ m, isLastAssistant, busy, editing, setEditing, onEdit, onRegenerate, onLightbox }: any) {
  const t = useT();
  const [copied, setCopied] = useState(false);
  const [draft, setDraft] = useState(m.content);
  const [speaking, setSpeaking] = useState(false);
  if (m.role === "user") {
    return (
      <div className="msg user">
        {m.attachments?.length > 0 && (
          <div className="attach-row">
            {m.attachments.map((a: any, i: number) => (
              <div className="attach" key={i}>
                {a.type === "image" ? <img src={fileUrl(`/api/uploads/file?path=${encodeURIComponent(a.path)}`)} alt="" onClick={() => onLightbox(fileUrl(`/api/uploads/file?path=${encodeURIComponent(a.path)}`))} /> : <FileText size={16} />}
                <span className="n">{a.name}</span>
              </div>
            ))}
          </div>
        )}
        {editing ? (
          <div style={{ width: "85%" }}>
            <textarea className="textarea" value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus />
            <div className="row" style={{ justifyContent: "flex-end", marginTop: 6 }}>
              <button className="btn ghost sm" onClick={() => setEditing(null)}>{t("Отмена")}</button>
              <button className="btn primary sm" onClick={() => onEdit(draft)}>{t("Отправить")}</button>
            </div>
          </div>
        ) : <div className="bubble">{m.content}</div>}
        {!editing && (
          <div className="msg-actions">
            <button className="icon-btn" title={t("Изменить")} disabled={busy} onClick={() => { setDraft(m.content); setEditing(m.id); }}><Pencil size={15} /></button>
            <button className="icon-btn" title={t("Копировать")} onClick={() => navigator.clipboard.writeText(m.content)}><Copy size={15} /></button>
          </div>
        )}
      </div>
    );
  }
  const meta = m.meta || {};
  const gen = (m.attachments || []).filter((a: any) => a.type === "generated_image");
  return (
    <div className="msg assistant">
      <div className="head">
        <div className="avatar"><Sparkles size={13} /></div>
        <span>{meta.model_name || "NeoAI"}</span>
        {meta.stats?.last_tps ? <span>· {meta.stats.last_tps} ток/с</span> : null}
        {meta.elapsed_s ? <span>· {meta.elapsed_s} с</span> : null}
        {meta.stopped && <span className="badge partial">остановлено</span>}
      </div>
      {meta.reasoning && <details><summary className="muted" style={{ cursor: "pointer", fontSize: ".88em" }}>Ход рассуждений</summary><div className="thinking">{meta.reasoning}</div></details>}
      {meta.tools?.length > 0 && (
        <details style={{ marginBottom: 8 }}><summary className="muted" style={{ cursor: "pointer", fontSize: ".88em" }}>Действия с проектом: {meta.tools.length}</summary>
          {meta.tools.map((tl: any, i: number) => <div key={i} className="status-line"><TermIcon size={13} /> {tl.name} {tl.args?.path || tl.args?.command || tl.args?.pattern || ""}</div>)}
        </details>
      )}
      <Markdown text={m.content} />
      {gen.length > 0 && (
        <div className="gen-images">
          {gen.map((g: any) => { const u = fileUrl(`/api/images/file/${g.gallery_id}`); return <img key={g.gallery_id} src={u} alt="" onClick={() => onLightbox(u)} />; })}
        </div>
      )}
      {meta.sources?.length > 0 && <Sources sources={meta.sources} />}
      <div className="msg-actions">
        <button className="icon-btn" title={t("Копировать")} onClick={() => { navigator.clipboard.writeText(m.content); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>{copied ? <Check size={15} /> : <Copy size={15} />}</button>
        {isLastAssistant && <button className="icon-btn" title={t("Повторить")} disabled={busy} onClick={onRegenerate}><RotateCcw size={15} /></button>}
        <button className={`icon-btn ${speaking ? "on" : ""}`} title={t("Озвучить")} onClick={async () => {
          if (speaking) { stopSpeaking(); setSpeaking(false); return; }
          setSpeaking(true);
          try { await speak(m.content); } catch (e: any) { toast(e.message, "error"); } finally { setSpeaking(false); }
        }}><Volume2 size={15} /></button>
        <button className="icon-btn" title={t("Запомнить")} onClick={async () => {
          const content = window.prompt("Что запомнить из этого ответа?", m.content.slice(0, 300));
          if (content) { await api(`/api/messages/${m.id}/remember`, { body: { content } }); toast("Добавлено в память", "success"); }
        }}><BookmarkPlus size={15} /></button>
      </div>
    </div>
  );
}

function Sources({ sources }: { sources: any[] }) {
  return (
    <div className="sources">
      {sources.map((s) => (
        <a key={s.n} className="source" href={s.url} target="_blank" rel="noreferrer noopener" title={s.url}>
          <b>[{s.n}]</b><span>{s.title}</span>{s.date && <span className="muted">· {s.date}</span>}
        </a>
      ))}
    </div>
  );
}

function LiveView({ live, onLightbox }: { live: Live; onLightbox: (s: string) => void }) {
  return (
    <div className="msg assistant">
      <div className="head">
        <div className="avatar"><Sparkles size={13} /></div>
        <span>{live.model || "NeoAI"}</span>
        {live.task && <span className="badge">{live.task}{live.selection === "auto" ? " · авто" : ""}</span>}
      </div>
      {live.notices.map((n, i) => <div key={i} className="status-line" style={{ color: "var(--warn)" }}>{n}</div>)}
      {live.sources && <Sources sources={live.sources} />}
      {live.reasoning && <div className="thinking">{live.reasoning}</div>}
      {live.text && <Markdown text={live.text} />}
      {live.actions.map((a) => <ActionCard key={a.id} action={a} />)}
      {live.terminal && <div className="terminal mono">{live.terminal}</div>}
      {live.imageProgress && (
        <div style={{ marginTop: 8 }}>
          {live.imageProgress.preview && <img src={`data:image/jpeg;base64,${live.imageProgress.preview}`} style={{ width: 256, borderRadius: 12 }} alt="" onClick={() => onLightbox(`data:image/jpeg;base64,${live.imageProgress.preview}`)} />}
          {live.imageProgress.total && <div className="muted">Шаг {live.imageProgress.step} из {live.imageProgress.total}</div>}
        </div>
      )}
      {(live.status || (!live.text && !live.reasoning)) && <div className="status-line"><span className="spinner" /> {live.status || "Думаю…"}</div>}
    </div>
  );
}

export function ActionCard({ action }: { action: any }) {
  const [state, setState] = useState<string | undefined>(action.resolved);
  useEffect(() => setState(action.resolved), [action.resolved]);
  const p = action.payload;
  const decide = async (approved: boolean, remember = false) => {
    try {
      await api(`/api/actions/${action.id}`, { body: { approved, remember } });
      setState(approved ? "approved" : "denied");
    } catch (e: any) { toast(e.message, "error"); }
  };
  return (
    <div className="action-card">
      <div className="row">
        <b className="grow">{action.kind === "run_command" ? "ИИ хочет выполнить команду" : p.exists ? `Изменение файла ${p.path}` : `Новый файл ${p.path}`}</b>
        {state && <span className={`badge ${state === "approved" ? "ok" : "bad"}`}>{state === "approved" ? "разрешено" : "отклонено"}</span>}
      </div>
      {action.kind === "run_command" ? <div className="terminal mono" style={{ marginTop: 8 }}>{p.workspace}&gt; {p.command}</div> : <Diff text={p.diff} />}
      {!state && (
        <div className="row">
          <button className="btn primary sm" onClick={() => decide(true)}>Разрешить</button>
          {action.kind === "write_file" && <button className="btn sm" onClick={() => decide(true, true)} title="Изменения файлов в этой папке больше не будут требовать подтверждения">Разрешить для этой папки</button>}
          <button className="btn ghost sm" onClick={() => decide(false)}>Отклонить</button>
        </div>
      )}
    </div>
  );
}
