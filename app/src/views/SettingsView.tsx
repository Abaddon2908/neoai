import { useEffect, useRef, useState } from "react";
import { Download, ExternalLink, FolderOpen, KeyRound, Maximize, RefreshCw, RotateCcw, Trash2, Upload } from "lucide-react";
import { api, fmtMB, isTauri, pickFiles, pickFolder } from "../api";
import { Modal, Progress, SettingRow, Toggle } from "../components/ui";
import { toast, useStore } from "../store";
import { listAudioDevices, speak } from "../voice";

const TABS = [["general", "Общие"], ["appearance", "Внешний вид"], ["performance", "Производительность"], ["devices", "Устройства"],
  ["engines", "Движки"], ["storage", "Хранилище"], ["voice", "Голос"], ["internet", "Интернет"], ["images", "Изображения"],
  ["privacy", "История и данные"], ["api", "Локальный API"], ["updates", "Обновления и копии"]];
const ACCENTS = ["#e5484d", "#ff6b35", "#f5a524", "#3ecf8e", "#14b8a6", "#3b82f6", "#8b5cf6", "#ec4899", "#a1a1aa"];

export function SettingsView() {
  const [tab, setTab] = useState("general");
  return (
    <div className="view"><div className="view-pad" style={{ maxWidth: 980 }}>
      <h1 className="view-title">Настройки</h1>
      <p className="view-sub">Все данные и настройки хранятся только на этом компьютере. Телеметрия не собирается.</p>
      <div className="tabs" style={{ flexWrap: "wrap" }}>{TABS.map(([k, l]) => <button key={k} className={`tab ${tab === k ? "active" : ""}`} onClick={() => setTab(k)}>{l}</button>)}</div>
      <div className="fade-up" key={tab}>
        {tab === "general" && <General />}
        {tab === "appearance" && <Appearance />}
        {tab === "performance" && <Performance />}
        {tab === "devices" && <Devices />}
        {tab === "engines" && <Engines />}
        {tab === "storage" && <Storage />}
        {tab === "voice" && <Voice />}
        {tab === "internet" && <Internet />}
        {tab === "images" && <ImagesSettings />}
        {tab === "privacy" && <Privacy />}
        {tab === "api" && <ApiSettings />}
        {tab === "updates" && <Updates />}
      </div>
    </div></div>
  );
}

function useS() { const { settings, patchSettings, installed } = useStore(); return { s: settings, set: patchSettings, installed }; }

function General() {
  const { s, set, installed } = useS();
  const [autostart, setAutostart] = useState<boolean | null>(null);
  useEffect(() => { if (isTauri()) import("@tauri-apps/plugin-autostart").then((m) => m.isEnabled()).then(setAutostart).catch(() => setAutostart(null)); }, []);
  return (
    <div className="card">
      <SettingRow title="Язык интерфейса" desc="English — частичный перевод (навигация и основные элементы)">
        <select className="select" value={s.language} onChange={(e) => set({ language: e.target.value })}><option value="ru">Русский</option><option value="en">English (частично)</option></select>
      </SettingRow>
      <SettingRow title="Модель по умолчанию" desc="«Авто» — NeoAI выбирает модель под задачу">
        <select className="select" value={s.default_model} onChange={(e) => set({ default_model: e.target.value })}>
          <option value="auto">Авто</option>{installed.filter((m) => m.kind === "llm" || m.kind === "vision").map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
        </select>
      </SettingRow>
      <SettingRow title="Автозапуск с Windows" desc={isTauri() ? "Запускать NeoAI при входе в систему (свёрнутым в трей)" : "Доступно в настольном приложении"}>
        <Toggle on={!!autostart} disabled={autostart === null} onChange={async (v) => {
          const m = await import("@tauri-apps/plugin-autostart");
          try { v ? await m.enable() : await m.disable(); setAutostart(await m.isEnabled()); set({ autostart: v }); } catch (e: any) { toast(String(e), "error"); }
        }} />
      </SettingRow>
      <SettingRow title="Сворачивать в системный трей" desc="При закрытии окна NeoAI продолжает работать в трее (API и загрузки не прерываются)">
        <Toggle on={!!s.minimize_to_tray} onChange={async (v) => { await set({ minimize_to_tray: v }); if (isTauri()) (await import("@tauri-apps/api/core")).invoke("set_close_to_tray", { enabled: v }); }} />
      </SettingRow>
      <SettingRow title="Уведомления" desc="Сообщения о завершении загрузок, ошибках и снижении параметров">
        <Toggle on={!!s.notifications?.enabled} onChange={(v) => set({ notifications: { enabled: v } })} />
      </SettingRow>
      <SettingRow title="Мастер первого запуска" desc="Повторно определить оборудование и предложить комплект моделей">
        <button className="btn sm" onClick={() => set({ onboarding_done: false })}>Запустить</button>
      </SettingRow>
    </div>
  );
}

function Appearance() {
  const { s, set } = useS();
  return (
    <div className="card">
      <SettingRow title="Тема"><div className="chips">{[["dark", "Тёмная"], ["light", "Светлая"], ["system", "Системная"]].map(([k, l]) =>
        <button key={k} className={`chip ${s.theme === k ? "active" : ""}`} onClick={() => set({ theme: k })}>{l}</button>)}</div></SettingRow>
      <SettingRow title="Акцентный цвет">
        <div className="row">{ACCENTS.map((c) => <button key={c} onClick={() => set({ accent: c })} title={c}
          style={{ width: 26, height: 26, borderRadius: "50%", background: c, border: s.accent === c ? "2px solid var(--text)" : "2px solid transparent", cursor: "pointer" }} />)}
          <input type="color" value={s.accent} onChange={(e) => set({ accent: e.target.value })} title="Свой цвет" /></div>
      </SettingRow>
      <SettingRow title={`Размер текста: ${Math.round(s.font_scale * 100)}%`}>
        <input type="range" min={0.85} max={1.3} step={0.05} value={s.font_scale} onChange={(e) => set({ font_scale: +e.target.value })} style={{ width: 220 }} />
      </SettingRow>
      <SettingRow title="Полноэкранный режим" desc="Также клавиша F11">
        <button className="btn sm" onClick={toggleFullscreen}><Maximize size={14} /> Переключить</button>
      </SettingRow>
    </div>
  );
}

export async function toggleFullscreen() {
  if (isTauri()) {
    const { getCurrentWindow } = await import("@tauri-apps/api/window");
    const w = getCurrentWindow();
    await w.setFullscreen(!(await w.isFullscreen()));
  } else if (document.fullscreenElement) document.exitFullscreen();
  else document.documentElement.requestFullscreen();
}

function Performance() {
  const { s, set } = useS();
  const c = s.custom_profile;
  const gpus = useStore((st) => st.bootstrap?.gpus || []);
  const profiles = [
    ["auto", "Автоматический", "Параметры подбираются по оборудованию, модели и свободной памяти"],
    ["eco", "Экономичный", "Не больше половины VRAM, меньше потоков — можно работать параллельно с другими программами"],
    ["performance", "Производительный", "Максимум вычислений на видеокарте и максимальная скорость"],
    ["custom", "Пользовательский", "Ручная настройка всех параметров"],
  ];
  const setC = (patch: any) => set({ custom_profile: patch });
  return (
    <>
      <div className="grid2" style={{ marginBottom: 16 }}>
        {profiles.map(([k, t, d]) => (
          <div key={k} className="card" onClick={() => set({ performance_profile: k })}
            style={{ cursor: "pointer", borderColor: s.performance_profile === k ? "rgba(var(--accent-rgb),.6)" : undefined, background: s.performance_profile === k ? "rgba(var(--accent-rgb),.06)" : undefined }}>
            <b>{t}</b><div className="muted" style={{ fontSize: ".88em", marginTop: 4 }}>{d}</div>
          </div>
        ))}
      </div>
      {s.performance_profile === "custom" && (
        <div className="card fade-up">
          <h3>Пользовательский профиль</h3>
          <div className="grid2">
            <div className="field"><label>Вычислительное устройство</label>
              <select className="select" value={c.device} onChange={(e) => setC({ device: e.target.value })}>
                <option value="auto">Автоматически</option><option value="cpu">Только процессор</option><option value="hybrid">Видеокарта + оперативная память</option>
                {gpus.map((g: any) => <option key={g.index} value={`gpu:${g.index}`}>{g.name}</option>)}
              </select></div>
            <div className="field"><label>Ограничение видеопамяти, МБ</label><input className="input" type="number" placeholder="без ограничения" value={c.vram_limit_mb ?? ""} onChange={(e) => setC({ vram_limit_mb: e.target.value ? +e.target.value : null })} /></div>
            <div className="field"><label>Потоки процессора</label><input className="input" type="number" placeholder="по числу ядер" value={c.cpu_threads ?? ""} onChange={(e) => setC({ cpu_threads: e.target.value ? +e.target.value : null })} /></div>
            <div className="field"><label>GPU Offload (слоёв на GPU)</label><input className="input" type="number" placeholder="авто; -1 = все" value={c.gpu_layers ?? ""} onChange={(e) => setC({ gpu_layers: e.target.value === "" ? null : +e.target.value })} /></div>
            <div className="field"><label>Размер контекста, токенов</label>
              <select className="select" value={c.context_size} onChange={(e) => setC({ context_size: +e.target.value })}>{[2048, 4096, 8192, 16384, 32768, 65536, 131072].map((x) => <option key={x} value={x}>{x.toLocaleString("ru")}</option>)}</select></div>
            <div className="field"><label>Размер пакета (batch)</label>
              <select className="select" value={c.batch_size} onChange={(e) => setC({ batch_size: +e.target.value })}>{[128, 256, 512, 1024, 2048].map((x) => <option key={x}>{x}</option>)}</select></div>
            <div className="field"><label>Квантование KV-кэша</label>
              <select className="select" value={c.kv_cache_type} onChange={(e) => setC({ kv_cache_type: e.target.value })}><option value="f16">F16 (качество)</option><option value="q8_0">Q8_0 (−47% памяти)</option><option value="q4_0">Q4_0 (−72% памяти)</option></select></div>
            <div className="field"><label>Flash Attention</label>
              <select className="select" value={c.flash_attention} onChange={(e) => setC({ flash_attention: e.target.value })}><option value="auto">Авто</option><option value="on">Вкл.</option><option value="off">Выкл.</option></select></div>
          </div>
          <SettingRow title="Отображение модели в память (mmap)" desc="Быстрая загрузка; ОС сама управляет оперативной памятью"><Toggle on={c.use_mmap} onChange={(v) => setC({ use_mmap: v })} /></SettingRow>
          <SettingRow title="Закрепить модель в RAM (mlock)" desc="Исключает выгрузку в файл подкачки; требует свободной RAM"><Toggle on={c.mlock} onChange={(v) => setC({ mlock: v })} /></SettingRow>
          <p className="hint">Квантование весов модели (Q4_K_M, Q5_K_M, Q8_0…) определяется скачанным файлом: выберите вариант в каталоге или импортируйте нужный GGUF. Параметры применяются при следующей загрузке модели.</p>
        </div>
      )}
    </>
  );
}

function DeviceSelect({ value, onChange, allowCpuOnly }: any) {
  const gpus = useStore((st) => st.bootstrap?.gpus || []);
  return (
    <select className="select" value={value} onChange={(e) => onChange(e.target.value)} style={{ width: 280 }}>
      <option value="auto">Автоматически</option><option value="cpu">Процессор</option>
      {!allowCpuOnly && gpus.map((g: any) => <option key={g.index} value={`gpu:${g.index}`}>GPU {g.index}: {g.name} ({fmtMB(g.vram_total_mb)})</option>)}
    </select>
  );
}

function Devices() {
  const { s, set } = useS();
  const gpus = useStore((st) => st.bootstrap?.gpus || []);
  return (
    <div className="card">
      <p className="muted" style={{ marginTop: 0 }}>Обнаружено видеокарт: {gpus.length}. При нескольких GPU каждую задачу можно назначить отдельной карте.</p>
      <SettingRow title="Языковые модели (llama.cpp)" desc="CUDA_VISIBLE_DEVICES для процесса llama-server"><DeviceSelect value={s.devices.llm} onChange={(v: string) => set({ devices: { llm: v } })} /></SettingRow>
      <SettingRow title="Генерация изображений (ComfyUI)" desc="--cuda-device / --cpu"><DeviceSelect value={s.devices.image} onChange={(v: string) => set({ devices: { image: v } })} /></SettingRow>
      <SettingRow title="Распознавание речи (Whisper)" desc="Если CUDA-библиотеки недоступны, используется CPU"><DeviceSelect value={s.devices.stt} onChange={(v: string) => set({ devices: { stt: v } })} /></SettingRow>
      <SettingRow title="Эмбеддинги для поиска по документам" desc="По умолчанию CPU, чтобы не занимать VRAM"><DeviceSelect value={s.devices.embedding} onChange={(v: string) => set({ devices: { embedding: v } })} /></SettingRow>
    </div>
  );
}

const RELEASES = { llama: "https://github.com/ggml-org/llama.cpp/releases", comfy: "https://github.com/comfyanonymous/ComfyUI/releases" };

/** Прогресс загрузки движка: проценты, скорость, оставшееся время. */
function useRuntimeProgress(prefix: string) {
  const [p, setP] = useState<{ label: string; done: number; total: number; speed: number } | null>(null);
  const last = useRef<{ t: number; done: number; speed: number } | null>(null);
  useEffect(() => {
    const h = (e: any) => {
      const d = e.detail;
      if (!d.label?.startsWith(prefix)) return;
      const now = performance.now();
      let speed = last.current?.speed || 0;
      if (last.current && now - last.current.t > 800 && d.done >= last.current.done) {
        const inst = ((d.done - last.current.done) / (now - last.current.t)) * 1000;
        speed = speed ? speed * 0.6 + inst * 0.4 : inst;
        last.current = { t: now, done: d.done, speed };
      } else if (!last.current) last.current = { t: now, done: d.done, speed: 0 };
      setP({ label: d.label.slice(prefix.length).trim(), done: d.done, total: d.total, speed });
    };
    window.addEventListener("neoai-runtime-progress", h);
    return () => window.removeEventListener("neoai-runtime-progress", h);
  }, [prefix]);
  return p;
}

function RuntimeStatus({ busy, prog }: { busy?: string; prog: any }) {
  if (!busy) return null;
  const downloading = prog && prog.total > 0 && prog.done < prog.total && busy.startsWith("Загрузка");
  const eta = downloading && prog.speed > 0 ? (prog.total - prog.done) / prog.speed : null;
  return (
    <div style={{ width: "100%", padding: "12px 0 14px", borderBottom: "1px solid var(--line)" }}>
      <div className="row hint" style={{ marginBottom: 6 }}>
        <span className="spinner" />
        <span className="grow" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{busy}</span>
        {downloading && <span className="mono">{Math.floor((prog.done / prog.total) * 100)}% · {fmtMB(prog.done / 1048576)} из {fmtMB(prog.total / 1048576)}{prog.speed > 0 ? ` · ${fmtMB(prog.speed / 1048576)}/с` : ""}{eta ? ` · ≈${eta > 90 ? Math.ceil(eta / 60) + " мин" : Math.ceil(eta) + " с"}` : ""}</span>}
      </div>
      {downloading && <Progress value={prog.done / prog.total} />}
    </div>
  );
}

function Engines() {
  const { s, set } = useS();
  const [st, setSt] = useState<any>(null);
  const [check, setCheck] = useState<any>(null);
  const [selftest, setSelftest] = useState<any[] | null>(null);
  const [testing, setTesting] = useState(false);
  const llamaProg = useRuntimeProgress("llama.cpp:");
  const comfyProg = useRuntimeProgress("ComfyUI:");
  const load = () => api("/api/runtimes").then(setSt);
  useEffect(() => { load(); const h = setInterval(load, 1500); return () => clearInterval(h); }, []);
  if (!st) return <span className="spinner" />;
  const install = (c: string) => api(`/api/runtimes/${c}/install`, { method: "POST" }).then(load).catch((e) => toast(e.message, "error"));
  const cancel = (c: string) => api(`/api/runtimes/${c}/cancel`, { method: "POST" }).then(() => { toast("Загрузка отменена"); load(); });
  const fromFile = async (c: string) => {
    const paths = c === "llama"
      ? await pickFiles("Архивы llama.cpp: llama-…-bin-win-….zip и cudart-llama-bin-win-….zip", ["zip"])
      : await pickFiles("Архив ComfyUI_windows_portable_….7z", ["7z"]);
    if (!paths.length) return;
    try { await api(`/api/runtimes/${c}/install-local`, { body: { paths } }); toast("Установка из файла начата"); load(); }
    catch (e: any) { toast(e.message, "error"); }
  };
  const Actions = ({ c }: { c: "llama" | "comfy" }) => {
    const comp = st[c];
    return (
      <div className="row" style={{ justifyContent: "flex-end" }}>
        {st.busy[c] ? <button className="btn sm" onClick={() => cancel(c)}>Отменить</button> : <>
          <button className="btn sm primary" onClick={() => install(c)}>{comp.installed ? (c === "llama" ? "Обновить" : "Переустановить") : "Установить"}</button>
          <button className="btn sm" onClick={() => fromFile(c)} title="Установить из архива, скачанного в браузере">Из файла…</button>
          {comp.previous && <button className="btn sm" onClick={() => api(`/api/runtimes/${c}/rollback`, { method: "POST" }).then(load).catch((e) => toast(e.message, "error"))}><RotateCcw size={13} /> Откат</button>}
        </>}
      </div>
    );
  };
  return (
    <>
      <div className="card" style={{ marginBottom: 14 }}>
        <h3>llama.cpp — языковые модели</h3>
        <SettingRow title={st.llama.installed ? `Установлен: ${st.llama.active || "внешний"}` : "Не установлен"} desc={st.llama.reason || (st.llama.installed ? st.llama.path : "Движок для работы языковых моделей")}>
          <Actions c="llama" />
        </SettingRow>
        <RuntimeStatus busy={st.busy.llama} prog={llamaProg} />
        <SettingRow title="Сборка" desc="«Авто» выбирает CUDA под архитектуру GPU и драйвер (Blackwell — CUDA 12.8+), иначе Vulkan или CPU">
          <select className="select" value={s.runtime?.llama_variant || "auto"} onChange={(e) => set({ runtime: { llama_variant: e.target.value } })}>
            <option value="auto">Авто</option><option value="vulkan">Vulkan</option><option value="cpu">CPU</option></select>
        </SettingRow>
        <div className="row">
          <button className="btn sm" onClick={async () => { try { setCheck(await api("/api/runtimes/llama/check")); } catch (e: any) { toast(e.message, "error"); } }}><RefreshCw size={13} /> Проверить новую версию</button>
          <a className="btn sm ghost" href={RELEASES.llama}><ExternalLink size={13} /> Скачать вручную</a>
        </div>
        {check && <div className="hint" style={{ marginTop: 8 }}>Последняя: {check.latest} ({check.variant}). {check.update_available ? "Доступно обновление." : "Установлена актуальная."} {check.reason}{check.main ? ` Файлы: ${[check.main, ...(check.extra || [])].join(", ")}` : ""}</div>}
      </div>
      <div className="card" style={{ marginBottom: 14 }}>
        <h3>ComfyUI — генерация изображений</h3>
        <SettingRow title={st.comfy.installed ? `Установлен: ${st.comfy.active || "внешний"}` : "Не установлен"} desc="Портативная сборка с PyTorch (CUDA 12.8+, поддерживает RTX 20–50). Архив ≈2 ГБ, после распаковки ≈6 ГБ.">
          <Actions c="comfy" />
        </SettingRow>
        <RuntimeStatus busy={st.busy.comfy} prog={comfyProg} />
        <div className="row">
          <a className="btn sm ghost" href={RELEASES.comfy}><ExternalLink size={13} /> Скачать вручную</a>
        </div>
        <p className="hint">Скачать вручную: для llama.cpp нужны два архива одной версии CUDA (llama-…-bin-win-cuda-….zip и cudart-llama-bin-win-cuda-….zip), для ComfyUI — ComfyUI_windows_portable_nvidia.7z. Затем нажмите «Из файла…». Критические компоненты не обновляются автоматически, предыдущая версия сохраняется для отката.</p>
      </div>
      <div className="card">
        <h3>Проверка работоспособности</h3>
        <button className="btn sm" disabled={testing} onClick={async () => { setTesting(true); try { setSelftest(await api("/api/selftest", { method: "POST" })); } catch (e: any) { toast(e.message, "error"); } setTesting(false); }}>
          {testing ? <span className="spinner" /> : null} Запустить самопроверку</button>
        {selftest && <table className="t" style={{ marginTop: 12 }}><tbody>{selftest.map((r) => <tr key={r.name}><td>{r.ok ? "✅" : "⚠️"} {r.name}</td><td className="muted">{r.detail}</td></tr>)}</tbody></table>}
        <p className="hint">Если у вас установлен Ollama, его модели автоматически появляются в списке (с пометкой «Ollama»).</p>
      </div>
    </>
  );
}

function Storage() {
  const { s, set } = useS();
  const boot = useStore((st) => st.bootstrap);
  const [st, setSt] = useState<any>(null);
  const [pending, setPending] = useState<{ kind: string; label: string; target: string; size_mb: number } | null>(null);
  const [progress, setProgress] = useState<any>(null);
  const load = () => api("/api/storage").then(setSt).catch((e) => toast(e.message, "error"));
  useEffect(() => {
    load();
    const onP = (e: any) => setProgress(e.detail);
    const onC = () => { setProgress(null); load(); };
    window.addEventListener("neoai-storage-progress", onP);
    window.addEventListener("neoai-storage-changed", onC);
    return () => { window.removeEventListener("neoai-storage-progress", onP); window.removeEventListener("neoai-storage-changed", onC); };
  }, []);

  async function choose(f: any) {
    const p = await pickFolder(`Новая папка: ${f.label}`);
    if (!p) return;
    setPending({ kind: f.kind, label: f.label, target: p, size_mb: f.size_mb });
  }
  async function apply(move: boolean) {
    if (!pending) return;
    const key = { models: "models_dir", runtimes: "runtimes_dir", images: "images_dir" }[pending.kind]!;
    try {
      if (move && pending.size_mb > 0) {
        await api("/api/storage/move", { body: { kind: pending.kind, target: pending.target } });
        toast("Перенос начат — не закрывайте NeoAI до завершения");
        setProgress({ kind: pending.kind, done: 0, total: pending.size_mb * 1048576 });
      } else {
        await set({ [key]: pending.target });
        toast("Папка изменена", "success");
        load();
      }
    } catch (e: any) { toast(e.message, "error"); }
    setPending(null);
  }

  return (
    <>
      <div className="card" style={{ marginBottom: 14 }}>
        <h3>Где хранятся данные</h3>
        {!st ? <span className="spinner" /> : st.folders.map((f: any) => (
          <SettingRow key={f.kind} title={`${f.label} · ${fmtMB(f.size_mb)}`}
            desc={<><span className="mono">{f.path}</span><br />Свободно на диске {f.drive}: {fmtMB(f.free_mb)} из {fmtMB(f.total_mb)}</>}>
            <button className="btn sm" disabled={!!st.busy || !!progress} onClick={() => choose(f)}><FolderOpen size={14} /> Изменить</button>
          </SettingRow>
        ))}
        {progress && (
          <div style={{ marginTop: 14 }}>
            <div className="row hint" style={{ marginBottom: 6 }}><span className="spinner" /> Перенос: {fmtMB(progress.done / 1048576)} из {fmtMB(progress.total / 1048576)}{progress.item ? ` · ${progress.item}` : ""}</div>
            <Progress value={progress.total ? progress.done / progress.total : null} />
          </div>
        )}
        <p className="hint">Модели и движки занимают десятки гигабайт — их удобно держать на отдельном диске. При переносе NeoAI выгружает модели из памяти, перемещает файлы и обновляет все пути.</p>
      </div>
      <div className="card">
        <SettingRow title="Токен Hugging Face" desc="Нужен только для моделей с принятием лицензии. Хранится локально.">
          <input className="input" type="password" style={{ width: 260 }} defaultValue={s.hf_token} onBlur={(e) => set({ hf_token: e.target.value })} placeholder="hf_…" /></SettingRow>
        <SettingRow title="Адрес источника моделей" desc="По умолчанию https://huggingface.co. Можно указать доверенное зеркало, если основной сайт недоступен.">
          <input className="input" style={{ width: 260 }} defaultValue={s.hf_endpoint} onBlur={(e) => set({ hf_endpoint: e.target.value || "https://huggingface.co" })} /></SettingRow>
        <SettingRow title="Папка настроек, чатов и памяти" desc={<span className="mono">{boot?.data_dir}</span>}><span /></SettingRow>
      </div>
      {pending && (
        <Modal title={pending.label} onClose={() => setPending(null)}>
          <p style={{ marginTop: 0 }}>Новая папка: <span className="mono">{pending.target}</span></p>
          {pending.size_mb > 0 ? (
            <p className="muted">Сейчас здесь {fmtMB(pending.size_mb)} файлов. Перенести их в новую папку? Это может занять несколько минут.</p>
          ) : <p className="muted">Текущая папка пуста — новые файлы будут сохраняться сюда.</p>}
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button className="btn ghost" onClick={() => setPending(null)}>Отмена</button>
            {pending.size_mb > 0 && <button className="btn" onClick={() => apply(false)} title="Старые файлы останутся на месте и перестанут использоваться">Только сменить папку</button>}
            <button className="btn primary" onClick={() => apply(true)}>{pending.size_mb > 0 ? "Перенести" : "Сохранить"}</button>
          </div>
        </Modal>
      )}
    </>
  );
}

function Voice() {
  const { s, set } = useS();
  const [devs, setDevs] = useState<{ inputs: MediaDeviceInfo[]; outputs: MediaDeviceInfo[] }>({ inputs: [], outputs: [] });
  const [vs, setVs] = useState<any>(null);
  useEffect(() => { listAudioDevices().then(setDevs).catch(() => {}); api("/api/voice/status").then(setVs); }, []);
  const v = s.voice;
  const sv = (patch: any) => set({ voice: patch });
  return (
    <div className="card">
      {vs && !vs.stt.models.length && <p className="hint" style={{ marginTop: 0 }}>Модель распознавания (Whisper) и голос Piper устанавливаются в «Библиотеке нейросетей → Голосовые модели».</p>}
      <SettingRow title="Микрофон"><select className="select" style={{ width: 280 }} value={v.input_device} onChange={(e) => sv({ input_device: e.target.value })}>
        <option value="">По умолчанию</option>{devs.inputs.map((d) => <option key={d.deviceId} value={d.deviceId}>{d.label || d.deviceId.slice(0, 12)}</option>)}</select></SettingRow>
      <SettingRow title="Устройство воспроизведения"><select className="select" style={{ width: 280 }} value={v.output_device} onChange={(e) => sv({ output_device: e.target.value })}>
        <option value="">По умолчанию</option>{devs.outputs.map((d) => <option key={d.deviceId} value={d.deviceId}>{d.label || d.deviceId.slice(0, 12)}</option>)}</select></SettingRow>
      <SettingRow title="Модель распознавания"><select className="select" style={{ width: 280 }} value={v.stt_model} onChange={(e) => sv({ stt_model: e.target.value })}>
        <option value="">Первая установленная</option>{vs?.stt.models.map((m: string) => <option key={m}>{m}</option>)}</select></SettingRow>
      <SettingRow title="Язык речи"><select className="select" value={v.language} onChange={(e) => sv({ language: e.target.value })}><option value="ru">Русский</option><option value="en">English</option><option value="auto">Автоопределение</option></select></SettingRow>
      <SettingRow title="Голос"><select className="select" style={{ width: 280 }} value={v.tts_voice} onChange={(e) => sv({ tts_voice: e.target.value })}>
        <option value="">Первый установленный</option>{vs?.voices.map((x: any) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></SettingRow>
      <SettingRow title={`Скорость речи: ${v.tts_speed.toFixed(2)}×`}><input type="range" min={0.5} max={2} step={0.05} value={v.tts_speed} onChange={(e) => sv({ tts_speed: +e.target.value })} style={{ width: 220 }} /></SettingRow>
      <SettingRow title={`Громкость: ${Math.round(v.tts_volume * 100)}%`}><input type="range" min={0} max={1} step={0.05} value={v.tts_volume} onChange={(e) => sv({ tts_volume: +e.target.value })} style={{ width: 220 }} /></SettingRow>
      <SettingRow title="Озвучивать ответы автоматически"><Toggle on={v.auto_speak} onChange={(x) => sv({ auto_speak: x })} /></SettingRow>
      <SettingRow title="Горячая клавиша голосового ввода" desc="Работает, когда окно NeoAI активно"><input className="input" style={{ width: 200 }} defaultValue={v.hotkey_record} onBlur={(e) => sv({ hotkey_record: e.target.value })} /></SettingRow>
      <button className="btn sm" onClick={() => speak("Привет! Так звучит выбранный голос NeoAI.").catch((e) => toast(e.message, "error"))}>Проверить голос</button>
    </div>
  );
}

function Internet() {
  const { s, set } = useS();
  const i = s.internet;
  return (
    <div className="card">
      <SettingRow title="Разрешить доступ в интернет" desc="Только для поиска, когда в чате включён переключатель «Интернет». Тексты страниц считаются недоверенными и не могут менять инструкции ИИ.">
        <Toggle on={i.enabled} onChange={(v) => set({ internet: { enabled: v } })} /></SettingRow>
      <SettingRow title="Поисковая система" desc="При недоступности выбранного источника автоматически используются резервные.">
        <select className="select" value={i.provider ?? "auto"} onChange={(e) => set({ internet: { provider: e.target.value } })}>
          <option value="auto">Авто</option><option value="google">Google</option><option value="yandex">Яндекс</option><option value="duckduckgo">DuckDuckGo</option><option value="wikipedia">Wikipedia</option>
        </select></SettingRow>
      <SettingRow title="Подключение через Tor" desc="Требуется запущенный Tor Browser или Tor-служба. Запросы идут через SOCKS5 без прямого резервного подключения. Проверка адресов страниц использует локальный DNS; полной анонимности нет.">
        <Toggle on={!!i.tor_enabled} onChange={(v) => set({ internet: { tor_enabled: v } })} /></SettingRow>
      {i.tor_enabled && <SettingRow title="SOCKS-порт Tor">
        <select className="select" value={i.tor_port ?? 9150} onChange={(e) => set({ internet: { tor_port: +e.target.value } })}>
          <option value={9150}>9150 — Tor Browser</option><option value={9050}>9050 — Tor-служба</option>
        </select></SettingRow>}
      <SettingRow title="Свой сервер SearXNG (необязательно)" desc="В режиме Авто используется первым, если Tor выключен."><input className="input" style={{ width: 280 }} defaultValue={i.searx_url} placeholder="http://localhost:8080" onBlur={(e) => set({ internet: { searx_url: e.target.value } })} /></SettingRow>
      <SettingRow title="Результатов поиска"><input className="input" type="number" min={1} max={15} style={{ width: 90 }} value={i.max_results} onChange={(e) => set({ internet: { max_results: +e.target.value } })} /></SettingRow>
      <SettingRow title="Открывать страниц для анализа"><input className="input" type="number" min={0} max={8} style={{ width: 90 }} value={i.fetch_pages} onChange={(e) => set({ internet: { fetch_pages: +e.target.value } })} /></SettingRow>
    </div>
  );
}

function ImagesSettings() {
  const { s, set } = useS();
  const im = s.images;
  return (
    <div className="card">
      <SettingRow title="Подтверждаю, что мне исполнилось 18 лет" desc="Требуется для включения художественного контента для взрослых">
        <Toggle on={im.age_confirmed} onChange={(v) => set({ images: { age_confirmed: v, adult_content: v ? im.adult_content : false } })} /></SettingRow>
      <SettingRow title="Художественный контент 18+" desc="В рамках закона и лицензий моделей. Изображения несовершеннолетних в сексуальном контексте и интимные изображения реальных людей блокируются всегда.">
        <Toggle on={im.adult_content} disabled={!im.age_confirmed} onChange={(v) => set({ images: { adult_content: v } })} /></SettingRow>
    </div>
  );
}

function Privacy() {
  const { s, set } = useS();
  return (
    <div className="card">
      <SettingRow title="Сохранять историю чатов" desc="Если выключено, история удаляется при каждом запуске NeoAI"><Toggle on={s.history.save} onChange={(v) => set({ history: { save: v } })} /></SettingRow>
      <SettingRow title="Хранить историю, дней" desc="0 — бессрочно; более старые чаты удаляются при запуске"><input className="input" type="number" min={0} style={{ width: 100 }} value={s.history.retention_days} onChange={(e) => set({ history: { retention_days: +e.target.value } })} /></SettingRow>
      <SettingRow title="Удалить всю историю чатов"><button className="btn sm danger" onClick={async () => {
        if (!window.confirm("Удалить все чаты без возможности восстановления?")) return;
        await api("/api/chats", { method: "DELETE" }); useStore.getState().loadChats(); useStore.setState({ chatId: null }); toast("История удалена", "success");
      }}><Trash2 size={14} /> Удалить</button></SettingRow>
      <SettingRow title="Управление памятью ИИ"><button className="btn sm" onClick={() => useStore.setState({ view: "memory" })}>Открыть</button></SettingRow>
    </div>
  );
}

function ApiSettings() {
  const { s, set } = useS();
  const a = s.api;
  return (
    <>
      <div className="card" style={{ marginBottom: 14 }}>
        <SettingRow title="Локальный API (совместим с OpenAI)" desc={`http://127.0.0.1:${a.port}/v1 — изменения применяются после перезапуска NeoAI`}><Toggle on={a.enabled} onChange={(v) => set({ api: { enabled: v } })} /></SettingRow>
        <SettingRow title="Порт"><input className="input" type="number" style={{ width: 110 }} value={a.port} onChange={(e) => set({ api: { port: +e.target.value } })} /></SettingRow>
        <SettingRow title="Доступ из локальной сети" desc="Требует API-ключа. Открывайте только в доверенной сети."><Toggle on={a.external_access} onChange={(v) => set({ api: { external_access: v } })} /></SettingRow>
        <SettingRow title="Разрешённые веб-источники (CORS)" desc="Через запятую, например http://localhost:3000"><input className="input" style={{ width: 280 }} defaultValue={(a.allowed_origins || []).join(", ")} onBlur={(e) => set({ api: { allowed_origins: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) } })} /></SettingRow>
      </div>
      <div className="card" style={{ marginBottom: 14 }}>
        <h3>API-ключи</h3>
        {(a.api_keys || []).map((k: string) => (
          <div className="row" key={k} style={{ marginBottom: 6 }}><code className="grow mono" style={{ fontSize: ".85em" }}>{k.slice(0, 10)}…{k.slice(-4)}</code>
            <button className="btn sm" onClick={() => { navigator.clipboard.writeText(k); toast("Ключ скопирован"); }}>Копировать</button>
            <button className="icon-btn" onClick={() => set({ api: { api_keys: a.api_keys.filter((x: string) => x !== k) } })}><Trash2 size={14} /></button></div>
        ))}
        <button className="btn sm" onClick={async () => { const r = await api("/api/api-keys", { method: "POST" }); navigator.clipboard.writeText(r.key); useStore.setState({ settings: await api("/api/settings") }); toast("Ключ создан и скопирован", "success"); }}><KeyRound size={14} /> Создать ключ</button>
        <p className="hint">Без ключей API доступен только программам на этом компьютере.</p>
      </div>
      <div className="card">
        <h3>Пример подключения</h3>
        <pre className="terminal mono">{`curl http://127.0.0.1:${a.port}/v1/chat/completions \\
  -H "Content-Type: application/json" ${a.api_keys?.length ? '\\\n  -H "Authorization: Bearer <ключ>" ' : ""}\\
  -d '{"model":"auto","messages":[{"role":"user","content":"Привет"}]}'`}</pre>
        <p className="hint">Эндпоинты: /v1/models, /v1/chat/completions (stream, tools, изображения), /v1/embeddings, /v1/images/generations, /v1/audio/transcriptions, /v1/audio/speech. Подходит для IDE (Continue, Cline), Telegram-ботов, сайтов и Minecraft-плагинов (HTTP-клиент Java).</p>
      </div>
    </>
  );
}

function Updates() {
  const { s, set } = useS();
  const [res, setRes] = useState<any>(null);
  const [backups, setBackups] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const loadB = () => api("/api/backups").then(setBackups);
  useEffect(() => { loadB(); }, []);
  return (
    <>
      <div className="card" style={{ marginBottom: 14 }}>
        <h3>Обновления</h3>
        <SettingRow title="Репозиторий обновлений (GitHub owner/repo)" desc="Откуда проверять новые версии NeoAI"><input className="input" style={{ width: 240 }} defaultValue={s.updates.repo} onBlur={(e) => set({ updates: { repo: e.target.value.trim() } })} /></SettingRow>
        <SettingRow title="Проверять при запуске"><Toggle on={s.updates.check_on_start} onChange={(v) => set({ updates: { check_on_start: v } })} /></SettingRow>
        <button className="btn" disabled={busy} onClick={async () => { setBusy(true); try { setRes(await api("/api/updates/check")); } catch (e: any) { toast(e.message, "error"); } setBusy(false); }}>{busy ? <span className="spinner" /> : <RefreshCw size={14} />} Проверить сейчас</button>
        {res && (
          <table className="t" style={{ marginTop: 12 }}><tbody>
            <tr><td>NeoAI</td><td>{res.app.status === "update" ? <>Доступна {res.app.latest} — <a href={res.app.url} target="_blank" rel="noreferrer">скачать</a></> : res.app.status === "current" ? "Установлена последняя версия" : res.app.message || res.app.error}</td></tr>
            <tr><td>llama.cpp</td><td>{res.llama.error ? res.llama.error : `${res.llama.current || "не установлен"} → ${res.llama.latest} (${res.llama.variant})`}</td></tr>
          </tbody></table>
        )}
      </div>
      <div className="card" style={{ marginBottom: 14 }}>
        <h3>Резервные копии</h3>
        <div className="row">
          <button className="btn" onClick={async () => { const r = await api("/api/backups", { body: {} }); toast(`Создана копия ${r.name}`, "success"); loadB(); }}><Download size={14} /> Создать (чаты, память, настройки)</button>
          <button className="btn ghost" onClick={async () => { const r = await api("/api/backups", { body: { include_images: true } }); toast(`Создана копия ${r.name}`, "success"); loadB(); }}>…и с изображениями</button>
        </div>
        <table className="t" style={{ marginTop: 12 }}><tbody>
          {backups.map((b) => <tr key={b.name}><td className="mono" style={{ fontSize: ".85em" }}>{b.name}</td><td>{fmtMB(b.size / 1048576)}</td>
            <td><button className="btn sm" onClick={async () => { if (!window.confirm("Восстановить эту копию? Текущее состояние будет сохранено отдельной копией.")) return; await api("/api/backups/restore", { body: { name: b.name } }); toast("Восстановлено. Перезапустите NeoAI.", "success"); loadB(); }}>Восстановить</button></td></tr>)}
        </tbody></table>
      </div>
      <div className="card">
        <h3>Импорт и экспорт настроек</h3>
        <div className="row">
          <button className="btn" onClick={async () => {
            const data = await api("/api/settings/export");
            const a = document.createElement("a");
            a.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
            a.download = "neoai-settings.json"; a.click();
          }}><Download size={14} /> Экспорт</button>
          <label className="btn"><Upload size={14} /> Импорт<input type="file" accept=".json" hidden onChange={async (e) => {
            const f = e.target.files?.[0]; if (!f) return;
            try { useStore.setState({ settings: await api("/api/settings/import", { body: JSON.parse(await f.text()) }) }); toast("Настройки импортированы", "success"); } catch (err: any) { toast(err.message, "error"); }
          }} /></label>
          <button className="btn ghost danger" onClick={async () => { if (window.confirm("Сбросить все настройки?")) useStore.setState({ settings: await api("/api/settings/reset", { method: "POST" }) }); }}>Сбросить настройки</button>
        </div>
        <p className="hint">Экспорт не включает токены и API-ключи.</p>
      </div>
    </>
  );
}
