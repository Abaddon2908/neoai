import { useEffect, useState } from "react";
import { CheckCircle2, Cpu, FolderOpen, HardDrive, Sparkles, XCircle } from "lucide-react";
import { api, fmtMB, pickFolder } from "../api";
import { Progress } from "../components/ui";
import { toast, useStore } from "../store";

export function Onboarding() {
  const { patchSettings, downloads, loadInstalled } = useStore();
  const [step, setStep] = useState(0);
  const [plan, setPlan] = useState<any>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [rt, setRt] = useState<any>(null);
  const [progress, setProgress] = useState<Record<string, any>>({});
  const [started, setStarted] = useState(false);
  const [selftest, setSelftest] = useState<any[] | null>(null);
  const [storage, setStorage] = useState<any>(null);
  const [base, setBase] = useState<string | null>(null);
  const [baseDisk, setBaseDisk] = useState<any>(null);
  useEffect(() => { api("/api/storage").then(setStorage).catch(() => {}); }, []);

  useEffect(() => {
    api("/api/onboarding/plan").then((p) => { setPlan(p); setSelected(new Set(p.bundle.map((b: any) => b.id))); }).catch((e) => toast(e.message, "error"));
    const h = (e: any) => setProgress((p) => ({ ...p, [e.detail.label]: e.detail }));
    window.addEventListener("neoai-runtime-progress", h);
    return () => window.removeEventListener("neoai-runtime-progress", h);
  }, []);
  useEffect(() => {
    if (step !== 3) return;
    const id = setInterval(() => api("/api/runtimes").then(setRt), 1500);
    return () => clearInterval(id);
  }, [step]);

  const finish = async () => { await patchSettings({ onboarding_done: true }); await loadInstalled(); };
  const needsImages = plan?.bundle.some((b: any) => selected.has(b.id) && b.kind === "image");
  const total = plan?.bundle.filter((b: any) => selected.has(b.id)).reduce((a: number, b: any) => a + b.approx_size_mb, 0) || 0;
  const isWindows = /Windows/i.test(plan?.hardware?.static?.os || "");

  async function chooseBase() {
    const p = await pickFolder("Папка для моделей, движков и изображений");
    if (!p) return;
    const used = (storage?.folders || []).filter((f: any) => f.size_mb > 50);
    if (used.length) {
      toast("В текущих папках уже есть файлы — перенесите их в «Настройки → Хранилище»", "warning");
      return;
    }
    setBase(p);
    // свободное место на выбранном диске
    try {
      await patchSettings({ models_dir: `${p}/models`, runtimes_dir: `${p}/runtimes`, images_dir: `${p}/images` });
      const st = await api("/api/storage");
      setStorage(st);
      setBaseDisk(st.folders[0]);
    } catch { /* ошибка уже показана */ }
  }

  async function install() {
    setStarted(true);
    try {
      if (!plan.runtimes.llama.installed) await api("/api/runtimes/llama/install", { method: "POST" });
      if (needsImages && !plan.runtimes.comfy.installed && isWindows) await api("/api/runtimes/comfy/install", { method: "POST" });
      for (const id of selected) {
        try { await api("/api/models/download", { body: { entry_id: id, confirmed: true } }); }
        catch (e: any) { toast(`${id}: ${e.message}`, "error"); }
      }
    } catch (e: any) { toast(e.message, "error"); }
  }

  const jobs = Object.values(downloads).filter((j: any) => selected.has(j.entry_id));
  const allDone = started && jobs.length > 0 && jobs.every((j: any) => j.state === "done" || j.state === "error") && rt && !rt.busy?.llama && !rt.busy?.comfy;

  return (
    <div className="view"><div className="wizard fade-up">
      <div className="row" style={{ marginBottom: 22 }}>
        <div className="logo"><div className="logo-mark"><Sparkles size={17} /></div><span>Neo<span className="ai">AI</span></span></div>
        <div className="grow" />
        <button className="btn ghost sm" onClick={finish}>Пропустить</button>
      </div>
      <div className="steps">{[0, 1, 2, 3, 4].map((i) => <div key={i} className={i <= step ? "done" : ""} />)}</div>

      {!plan ? <div className="row"><span className="spinner" /> Определение оборудования…</div> : <>
        {step === 0 && (<>
          <h1 className="view-title">Добро пожаловать в NeoAI</h1>
          <p className="view-sub">Локальный ИИ-помощник: всё работает на вашем компьютере, без подписок и облака. Мы определили оборудование:</p>
          <div className="grid2" style={{ marginBottom: 20 }}>
            {plan.hardware.gpus.map((g: any) => (
              <div className="card" key={g.index}><div className="muted">Видеокарта {g.index}</div><b>{g.name}</b>
                <div className="muted">{fmtMB(g.vram_total_mb)} VRAM · {g.architecture || "—"}</div></div>
            ))}
            {plan.hardware.gpus.length === 0 && <div className="card"><Cpu size={18} /> NVIDIA GPU не найдена — будет использован процессор</div>}
            <div className="card"><div className="muted">Процессор и память</div><b>{plan.hardware.static.cpu_name}</b><div className="muted">{fmtMB(plan.hardware.ram_total_mb)} RAM</div></div>
          </div>
          <button className="btn primary" onClick={() => setStep(1)}>Далее</button>
        </>)}

        {step === 1 && (<>
          <h1 className="view-title">Проверка совместимости</h1>
          <p className="view-sub">Уровень оборудования: <b>{({ cpu: "CPU", "4gb": "до 4 ГБ VRAM", "6gb": "6 ГБ VRAM", "8gb": "8 ГБ VRAM", high: "12+ ГБ VRAM" } as any)[plan.recommendation.tier]}</b></p>
          <div className="card" style={{ marginBottom: 20 }}>
            {plan.checks.map((c: any) => (
              <div className="check" key={c.name}>{c.ok ? <CheckCircle2 size={18} color="var(--ok)" /> : <XCircle size={18} color="var(--warn)" />}
                <b style={{ width: 200 }}>{c.name}</b><span className="muted">{c.detail}</span></div>
            ))}
          </div>
          <div className="row"><button className="btn ghost" onClick={() => setStep(0)}>Назад</button><button className="btn primary" onClick={() => setStep(2)}>Далее</button></div>
        </>)}

        {step === 2 && (<>
          <h1 className="view-title">Рекомендуемый комплект</h1>
          <p className="view-sub">Подобран под ваше оборудование. Снимите отметки с ненужного — всё можно установить позже в «Библиотеке нейросетей».</p>
          <div className="card" style={{ marginBottom: 14 }}>
            {plan.bundle.map((b: any) => (
              <label className="check" key={b.id} style={{ cursor: "pointer" }}>
                <input type="checkbox" checked={selected.has(b.id)} onChange={(e) => { const s = new Set(selected); e.target.checked ? s.add(b.id) : s.delete(b.id); setSelected(s); }} />
                <div className="grow"><b>{b.name}</b><div className="muted" style={{ fontSize: ".85em" }}>{b.description}</div></div>
                <span className="badge">≈{fmtMB(b.approx_size_mb)}</span>
              </label>
            ))}
          </div>
          <div className="card" style={{ marginBottom: 14 }}>
            <div className="row">
              <HardDrive size={18} />
              <div className="grow">
                <b>Куда устанавливать</b>
                <div className="hint mono">{base || storage?.folders?.[0]?.path?.replace(/[\\/]models$/, "") || "…"}</div>
                {(baseDisk || storage?.folders?.[0]) && (() => {
                  const d = baseDisk || storage.folders[0];
                  const need = total + 8000;
                  const ok = d.free_mb == null || d.free_mb > need;
                  return <div className="hint" style={{ color: ok ? undefined : "var(--err)" }}>
                    Свободно на диске {d.drive}: {fmtMB(d.free_mb)} · потребуется ≈{fmtMB(need)} (модели + движки){ok ? "" : " — недостаточно места"}
                  </div>;
                })()}
              </div>
              <button className="btn sm" onClick={chooseBase}><FolderOpen size={14} /> Выбрать диск или папку</button>
            </div>
          </div>
          <p className="muted">Будут установлены движки: llama.cpp{needsImages ? (isWindows ? ", ComfyUI (≈2 ГБ)" : " (ComfyUI — вручную, вне Windows)") : ""}. Модели: ≈{fmtMB(total)}.</p>
          <div className="row"><button className="btn ghost" onClick={() => setStep(1)}>Назад</button>
            <button className="btn primary" onClick={() => { setStep(3); install(); }}>Установить ({fmtMB(total)})</button></div>
        </>)}

        {step === 3 && (<>
          <h1 className="view-title">Установка</h1>
          <p className="view-sub">Загрузка идёт из официальных источников с проверкой контрольных сумм. Можно свернуть окно — установка продолжится.</p>
          <div className="card" style={{ marginBottom: 14 }}>
            <div className="check"><b className="grow">llama.cpp</b>{rt?.busy?.llama ? <span className="row"><span className="spinner" /> {rt.busy.llama}</span> : rt?.llama?.installed ? <span className="badge ok">готово</span> : <span className="badge">ожидание</span>}</div>
            {needsImages && isWindows && <div className="check"><b className="grow">ComfyUI</b>{rt?.busy?.comfy ? <span className="row"><span className="spinner" /> {rt.busy.comfy}</span> : rt?.comfy?.installed ? <span className="badge ok">готово</span> : <span className="badge">ожидание</span>}</div>}
            {Object.values(progress).map((p: any) => p.total > 0 && p.done < p.total && <div key={p.label} style={{ padding: "6px 0" }}><div className="hint">{p.label}</div><Progress value={p.done / p.total} /></div>)}
            {jobs.map((j: any) => (
              <div key={j.id} style={{ padding: "8px 0", borderTop: "1px solid var(--line)" }}>
                <div className="row"><span className="grow">{j.name}</span><span className="muted">{j.state === "done" ? "готово" : j.state === "error" ? "ошибка" : j.progress != null ? `${Math.round(j.progress * 100)}%` : "…"}</span></div>
                <Progress value={j.state === "done" ? 1 : j.progress} />
                {j.error && <div style={{ color: "var(--err)", fontSize: ".85em" }}>{j.error}</div>}
              </div>
            ))}
          </div>
          <div className="row">
            <button className="btn ghost" onClick={finish}>Продолжить в фоне</button>
            <button className="btn primary" disabled={!allDone} onClick={() => setStep(4)}>Далее</button>
          </div>
        </>)}

        {step === 4 && (<>
          <h1 className="view-title">Проверка работоспособности</h1>
          <p className="view-sub">NeoAI запустит модель и выполнит тестовый запрос.</p>
          {!selftest ? <button className="btn primary" onClick={async () => { try { setSelftest(await api("/api/selftest", { method: "POST" })); } catch (e: any) { toast(e.message, "error"); } }}>Запустить проверку</button> : (
            <div className="card" style={{ marginBottom: 16 }}>{selftest.map((r) => (
              <div className="check" key={r.name}>{r.ok ? <CheckCircle2 size={18} color="var(--ok)" /> : <XCircle size={18} color="var(--warn)" />}<b style={{ width: 240 }}>{r.name}</b><span className="muted">{r.detail}</span></div>))}</div>
          )}
          <div className="row" style={{ marginTop: 16 }}><button className="btn primary" onClick={finish}>Открыть NeoAI</button></div>
        </>)}
      </>}
    </div></div>
  );
}
