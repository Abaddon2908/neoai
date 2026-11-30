import { useEffect, useState } from "react";
import hljs from "highlight.js";
import { File, Folder, FolderOpen, Play, RefreshCw, ShieldCheck, ShieldOff, Terminal, X } from "lucide-react";
import { api, pickFolder, stream } from "../api";
import { ChatPanel } from "../components/ChatPanel";
import { toast, useStore } from "../store";

export function CodeView() {
  const { chatId, chats, loadChats, settings } = useStore();
  const chat = chats.find((c) => c.id === chatId && c.mode === "code");
  const [project, setProject] = useState<any>(null);
  const [tree, setTree] = useState<any[]>([]);
  const [file, setFile] = useState<{ path: string; text: string } | null>(null);
  const [term, setTerm] = useState<string>("");
  const [running, setRunning] = useState(false);

  const refresh = async () => {
    if (!chat) return;
    try {
      setProject(await api(`/api/code/project?chat_id=${chat.id}`));
      setTree(await api(`/api/code/tree?chat_id=${chat.id}`));
    } catch (e: any) { toast(e.message, "error"); }
  };
  useEffect(() => { setFile(null); setTerm(""); refresh(); }, [chat?.id]);

  async function openFolder() {
    const path = await pickFolder("Выберите папку проекта");
    if (!path) return;
    try {
      const r = await api("/api/code/open", { body: { path } });
      await loadChats();
      useStore.setState({ chatId: r.chat.id, view: "code" });
      toast(`Проект открыт: ${r.project.types.join(", ") || "тип не определён"}`, "success");
    } catch (e: any) { toast(e.message, "error"); }
  }

  async function openFile(path: string) {
    try { setFile({ path, text: await api(`/api/code/file?chat_id=${chat.id}&path=${encodeURIComponent(path)}`) }); }
    catch (e: any) { toast(e.message, "error"); }
  }

  async function runCmd(command: string) {
    if (!window.confirm(`Выполнить команду в папке проекта?\n\n${command}`)) return;
    setRunning(true);
    setTerm((t) => t + `\n$ ${command}\n`);
    try {
      await stream("/api/code/run", { chat_id: chat.id, command }, (ev) => {
        if (ev.type === "terminal") setTerm((t) => t + ev.text);
        if (ev.type === "terminal_done") setTerm((t) => t + `\n[код выхода ${ev.exit_code}, ${ev.duration_s} с]\n`);
      });
    } catch (e: any) { toast(e.message, "error"); }
    setRunning(false);
    refresh();
  }

  async function toggleTrust() {
    const r = await api("/api/code/trust", { body: { path: project.root, trusted: !project.trusted } });
    useStore.setState({ settings: { ...settings, code: { ...settings.code, trusted_folders: r.trusted_folders } } });
    refresh();
  }

  if (!chat) {
    const codeChats = chats.filter((c) => c.mode === "code");
    return (
      <div className="view"><div className="view-pad">
        <h1 className="view-title">Программирование</h1>
        <p className="view-sub">ИИ получает доступ только к выбранной папке. Изменения файлов показываются в виде diff и применяются после вашего подтверждения; команды терминала всегда требуют подтверждения.</p>
        <button className="btn primary" onClick={openFolder}><FolderOpen size={16} /> Открыть папку проекта</button>
        <div className="grid3" style={{ marginTop: 22 }}>
          {["Java · Maven · Gradle", "Minecraft Fabric · Forge · Paper", "Python · JS · TS · PHP", "HTML/CSS · SQL · C#"].map((x) => <div className="card" key={x}><span className="muted">{x}</span></div>)}
        </div>
        {codeChats.length > 0 && (<>
          <h3 style={{ marginTop: 28 }}>Недавние проекты</h3>
          {codeChats.map((c) => (
            <div key={c.id} className="sb-chat" style={{ padding: "10px 12px" }} onClick={() => useStore.setState({ chatId: c.id })}>
              <Folder size={15} /><span>{c.title} <span className="muted">— {c.workspace}</span></span>
            </div>
          ))}
        </>)}
      </div></div>
    );
  }

  const highlighted = file ? safeHighlight(file.text, file.path) : "";
  return (
    <div className="view" style={{ overflow: "hidden" }}>
      <div className="code-layout">
        <div className="code-tree">
          <div className="row" style={{ padding: "4px 8px 10px" }}>
            <b className="grow" style={{ overflow: "hidden", textOverflow: "ellipsis" }} title={project?.root}>{project?.root?.split(/[\\/]/).pop()}</b>
            <button className="icon-btn" title="Обновить" onClick={refresh}><RefreshCw size={15} /></button>
            <button className="icon-btn" title="Закрыть проект" onClick={() => useStore.setState({ chatId: null })}><X size={15} /></button>
          </div>
          {project && (
            <div style={{ padding: "0 8px 10px" }}>
              <div className="chips">{project.types.map((t: string) => <span key={t} className="badge accent">{t}</span>)}</div>
              <button className="btn ghost sm" style={{ marginTop: 8 }} onClick={toggleTrust}
                title="В доверенной папке ИИ сохраняет файлы без подтверждения (с резервной копией). Команды всё равно подтверждаются.">
                {project.trusted ? <><ShieldCheck size={14} /> Доверенная папка</> : <><ShieldOff size={14} /> Правки с подтверждением</>}
              </button>
            </div>
          )}
          {tree.map((e) => (
            <div key={e.path} className={`tree-item ${file?.path === e.path ? "active" : ""}`} style={{ paddingLeft: 8 + e.depth * 12 }}
              onClick={() => !e.dir && openFile(e.path)} title={e.path}>
              {e.dir ? <Folder size={13} /> : <File size={13} />} {e.name}
            </div>
          ))}
        </div>
        <div className="code-file">
          <div className="code-toolbar">
            <div className={`path ${file ? "mono" : "none"}`} title={file?.path}>{file?.path || "Файл не выбран"}</div>
            <div className="cmds">
              {project && Object.entries(project.commands || {}).map(([k, cmd]: any) => (
                <button key={k} className="btn xs" disabled={running} onClick={() => runCmd(cmd)} title={cmd}><Play size={11} /> {LABELS[k] || k}</button>
              ))}
              <button className="btn xs" disabled={running} onClick={() => { const c = window.prompt("Команда терминала:"); if (c) runCmd(c); }}><Terminal size={11} /> Терминал</button>
            </div>
          </div>
          {file ? <pre className="mono"><code className="hljs" dangerouslySetInnerHTML={{ __html: highlighted }} /></pre> : <div className="empty">Выберите файл в дереве слева</div>}
          {term && (
            <div style={{ borderTop: "1px solid var(--line)", padding: 10 }}>
              <div className="row"><b className="grow" style={{ fontSize: ".85em" }}>Терминал {running && <span className="spinner" />}</b><button className="btn ghost sm" onClick={() => setTerm("")}>Очистить</button></div>
              <div className="terminal mono" style={{ marginTop: 6 }}>{term}</div>
            </div>
          )}
        </div>
        <div className="code-chat">
          <ChatPanel chatId={chat.id} mode="code" compact />
        </div>
      </div>
    </div>
  );
}

const LABELS: Record<string, string> = { build: "Сборка", test: "Тесты", clean: "Очистка", install: "Зависимости", run_client: "Запуск клиента",
  git_status: "git status", git_diff: "git diff", git_log: "git log" };

function safeHighlight(text: string, path: string): string {
  const ext = path.split(".").pop()?.toLowerCase() || "";
  const map: Record<string, string> = { kt: "kotlin", kts: "kotlin", py: "python", js: "javascript", ts: "typescript", tsx: "typescript", jsx: "javascript",
    cs: "csharp", gradle: "groovy", yml: "yaml", md: "markdown", htm: "html", html: "xml", toml: "ini", properties: "properties" };
  const lang = map[ext] || ext;
  try {
    if (text.length > 400000) throw new Error("big");
    return hljs.getLanguage(lang) ? hljs.highlight(text, { language: lang }).value : hljs.highlightAuto(text).value;
  } catch {
    return text.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]!));
  }
}
