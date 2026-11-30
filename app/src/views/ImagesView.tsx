import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ChevronDown, ChevronRight, Download, Eraser, ImagePlus, Trash2, Wand2, Copy as CopyIcon, Square } from "lucide-react";
import { api, fileToB64, fileUrl, stream } from "../api";
import { Lightbox, Progress } from "../components/ui";
import { toast, useStore } from "../store";

const MODES = [
  { id: "txt2img", label: "Создать" },
  { id: "img2img", label: "Изменить" },
  { id: "inpaint", label: "Inpainting" },
  { id: "outpaint", label: "Outpainting" },
  { id: "reference", label: "По референсу" },
  { id: "upscale", label: "Увеличить" },
  { id: "detail", label: "Детализация" },
  { id: "background", label: "Фон" },
];
const ASPECTS = ["1:1", "3:4", "4:3", "2:3", "3:2", "9:16", "16:9", "21:9"];
const NEEDS_IMAGE = new Set(["img2img", "inpaint", "outpaint", "reference", "upscale", "detail", "background"]);

export function ImagesView() {
  const { settings, patchSettings, setView } = useStore();
  const [opts, setOpts] = useState<any>(null);
  const [mode, setMode] = useState("txt2img");
  const [prompt, setPrompt] = useState("");
  const [negative, setNegative] = useState("");
  const [preset, setPreset] = useState("auto");
  const [aspect, setAspect] = useState("1:1");
  const [count, setCount] = useState(1);
  const [model, setModel] = useState("");
  const [adv, setAdv] = useState(false);
  const [p, setP] = useState<any>({ width: "", height: "", steps: "", cfg: "", sampler: "", scheduler: "", seed: "", denoise: "" });
  const [loras, setLoras] = useState<{ name: string; strength: number }[]>([]);
  const [vae, setVae] = useState("");
  const [cn, setCn] = useState<{ name: string; strength: number; file?: File } | null>(null);
  const [inputFile, setInputFile] = useState<File | null>(null);
  const [inputUrl, setInputUrl] = useState<string>("");
  const [outpaint, setOutpaint] = useState({ left: 0, top: 0, right: 256, bottom: 0 });
  const [bg, setBg] = useState({ action: "remove", color: "#ffffff", prompt: "" });
  const [running, setRunning] = useState(false);
  const [progress, setProgress] = useState<any>(null);
  const [result, setResult] = useState<any>(null);
  const [gallery, setGallery] = useState<any[]>([]);
  const [lightbox, setLightbox] = useState<string | null>(null);
  const maskRef = useRef<HTMLCanvasElement>(null);
  const imgElRef = useRef<HTMLImageElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const startRef = useRef(0);
  const [elapsed, setElapsed] = useState(0);

  const loadOpts = () => api("/api/images/options").then((o) => { setOpts(o); if (!model && o.checkpoints[0]) setModel(o.checkpoints[0].id); });
  const loadGallery = () => api("/api/images/gallery?limit=120").then(setGallery);
  useEffect(() => { loadOpts().catch((e) => toast(e.message, "error")); loadGallery(); }, []);
  useEffect(() => {
    if (!running) return;
    const h = setInterval(() => setElapsed((performance.now() - startRef.current) / 1000), 200);
    return () => clearInterval(h);
  }, [running]);

  function pickInput(f: File | null) {
    setInputFile(f);
    if (inputUrl) URL.revokeObjectURL(inputUrl);
    setInputUrl(f ? URL.createObjectURL(f) : "");
  }

  async function maskB64(): Promise<string | undefined> {
    const c = maskRef.current, img = imgElRef.current;
    if (!c || !img) return;
    const out = document.createElement("canvas");
    out.width = img.naturalWidth; out.height = img.naturalHeight;
    const ctx = out.getContext("2d")!;
    ctx.fillStyle = "black"; ctx.fillRect(0, 0, out.width, out.height);
    ctx.drawImage(c, 0, 0, out.width, out.height);
    return out.toDataURL("image/png").split(",")[1];
  }

  async function run() {
    if (NEEDS_IMAGE.has(mode) && !inputFile) { toast("Загрузите исходное изображение", "warning"); return; }
    if (["txt2img", "img2img", "inpaint", "outpaint", "reference"].includes(mode) && !prompt.trim()) { toast("Опишите изображение", "warning"); return; }
    setRunning(true); setProgress(null); setResult(null);
    startRef.current = performance.now();
    try {
      if (mode === "background") {
        const image_b64 = await fileToB64(inputFile!);
        const r = bg.action === "remove"
          ? await api("/api/images/remove-bg", { body: { image_b64 } })
          : await api("/api/images/replace-bg", { body: { image_b64, color: bg.color, background_prompt: bg.action === "prompt" ? bg.prompt : undefined } });
        setResult({ images: [r], elapsed_s: ((performance.now() - startRef.current) / 1000).toFixed(1) });
        loadGallery();
        return;
      }
      const body: any = {
        mode, prompt, negative, preset, aspect, count, model, loras, vae: vae || undefined,
        width: p.width ? +p.width : undefined, height: p.height ? +p.height : undefined,
        steps: p.steps ? +p.steps : undefined, cfg: p.cfg ? +p.cfg : undefined, sampler: p.sampler || undefined,
        scheduler: p.scheduler || undefined, seed: p.seed === "" ? undefined : +p.seed, denoise: p.denoise ? +p.denoise : undefined,
      };
      if (mode === "upscale") body.scale_by = 2;
      if (inputFile) body.input_image_b64 = await fileToB64(inputFile);
      if (mode === "inpaint") body.mask_b64 = await maskB64();
      if (mode === "outpaint") body.outpaint = outpaint;
      if (cn?.file) { body.controlnet = { name: opts.controlnets.find((c: any) => c.id === cn.name)?.file, strength: cn.strength }; body.control_image_b64 = await fileToB64(cn.file); }
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      await stream("/api/images/generate", body, (ev) => {
        if (ev.type === "progress") setProgress((x: any) => ({ ...(x || {}), ...ev }));
        else if (ev.type === "done") { setResult(ev); loadGallery(); (ev.notes || []).forEach((n: string) => toast(n)); }
        else if (ev.type === "error") toast(ev.message, "error");
      }, ctrl.signal);
    } catch (e: any) {
      if (e.name !== "AbortError") toast(e.message, "error");
    } finally {
      setRunning(false);
      abortRef.current = null;
    }
  }

  async function stop() {
    await api("/api/images/interrupt", { method: "POST" }).catch(() => {});
    abortRef.current?.abort();
  }

  const useAsInput = async (gid: string) => {
    const blob = await (await fetch(fileUrl(`/api/images/file/${gid}`))).blob();
    pickInput(new File([blob], `${gid}.png`, { type: "image/png" }));
    if (mode === "txt2img") setMode("img2img");
    toast("Изображение выбрано как исходное");
  };

  if (opts && !opts.comfy_installed && !["background"].includes(mode)) {
    // показываем подсказку, но интерфейс остаётся доступен (удаление фона работает без ComfyUI)
  }
  const fam = opts?.checkpoints.find((c: any) => c.id === model)?.family;

  return (
    <div className="view img-view" style={{ overflow: "hidden" }}>
      <div className="img-layout">
        <div className="img-panel">
          <h1 className="view-title">Генерация изображений</h1>
          <p className="view-sub" style={{ marginBottom: 16 }}>Локально через ComfyUI{fam ? ` · ${fam.toUpperCase()}` : ""}</p>
          {opts && !opts.comfy_installed && (
            <div className="notice"><AlertTriangle size={15} /><span>Движок ComfyUI не установлен — <a href="#" onClick={(e) => { e.preventDefault(); useStore.setState({ view: "settings" }); }}>установить</a>. Удаление фона работает и без него.</span></div>
          )}
          {opts && opts.checkpoints.length === 0 && (
            <div className="notice"><AlertTriangle size={15} /><span>Нет моделей генерации — <a href="#" onClick={(e) => { e.preventDefault(); setView("library"); }}>открыть библиотеку</a>.</span></div>
          )}
          <div style={{ height: 6 }} />
          <div className="chips" style={{ marginBottom: 16 }}>
            {MODES.map((m) => <button key={m.id} className={`chip ${mode === m.id ? "active" : ""}`} onClick={() => setMode(m.id)}>{m.label}</button>)}
          </div>

          {NEEDS_IMAGE.has(mode) && (
            <div className="field">
              <label>Исходное изображение</label>
              {inputUrl ? (
                mode === "inpaint" ? <MaskEditor src={inputUrl} canvasRef={maskRef} imgRef={imgElRef} /> :
                  <div style={{ position: "relative" }}><img src={inputUrl} style={{ width: "100%", borderRadius: 12 }} alt="" ref={imgElRef} />
                    <button className="btn sm" style={{ position: "absolute", top: 8, right: 8 }} onClick={() => pickInput(null)}>Убрать</button></div>
              ) : (
                <label className="drop"><input type="file" accept="image/*" hidden onChange={(e) => pickInput(e.target.files?.[0] || null)} /><ImagePlus size={20} /><div>Выберите или перетащите изображение</div></label>
              )}
              {mode === "inpaint" && inputUrl && <div className="hint">Закрасьте область, которую нужно перерисовать.</div>}
            </div>
          )}

          {mode === "background" ? (
            <>
              <div className="chips" style={{ marginBottom: 12 }}>
                {[["remove", "Удалить фон"], ["color", "Заменить цветом"], ["prompt", "Сгенерировать новый фон"]].map(([k, l]) =>
                  <button key={k} className={`chip ${bg.action === k ? "active" : ""}`} onClick={() => setBg({ ...bg, action: k })}>{l}</button>)}
              </div>
              {bg.action === "color" && <div className="field"><label>Цвет фона</label><input type="color" value={bg.color} onChange={(e) => setBg({ ...bg, color: e.target.value })} /></div>}
              {bg.action === "prompt" && <div className="field"><label>Описание нового фона</label><textarea className="textarea" value={bg.prompt} onChange={(e) => setBg({ ...bg, prompt: e.target.value })} placeholder="sunny beach, soft light" /></div>}
              {!opts?.rembg && <div className="hint" style={{ marginBottom: 12 }}>Требуется модель U²-Net из «Библиотеки нейросетей» (категория «Генерация изображений»).</div>}
            </>
          ) : mode !== "upscale" && (
            <>
              <div className="field">
                <label>Описание изображения</label>
                <textarea className="textarea" value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="Например: a cozy cabin in snowy mountains, golden hour" />
                <div className="hint">Модели лучше понимают английский. Через чат («Нарисуй …») русский запрос переводится автоматически.</div>
              </div>
              {fam !== "flux" && (
                <div className="field"><label>Негативный промпт</label><input className="input" value={negative} onChange={(e) => setNegative(e.target.value)} placeholder="blurry, lowres, watermark" /></div>
              )}
              <div className="field">
                <label>Нейросеть</label>
                <select className="select" value={model} onChange={(e) => setModel(e.target.value)} disabled={!opts?.checkpoints.length}>
                  {!opts?.checkpoints.length && <option value="">Нет установленных моделей</option>}
                  {opts?.checkpoints.map((c: any) => <option key={c.id} value={c.id}>{c.name} · {c.family.toUpperCase()}</option>)}
                </select>
              </div>
              <div className="field"><label>Режим</label>
                <div className="chips">{opts && Object.entries(opts.presets).map(([k, l]: any) => <button key={k} className={`chip ${preset === k ? "active" : ""}`} onClick={() => setPreset(k)}>{l}</button>)}</div>
              </div>
              {mode === "txt2img" && (
                <div className="field"><label>Соотношение сторон</label>
                  <div className="chips">{ASPECTS.map((a) => <button key={a} className={`chip ${aspect === a ? "active" : ""}`} onClick={() => setAspect(a)}>{a}</button>)}</div>
                </div>
              )}
              {mode === "outpaint" && (
                <div className="field"><label>Расширение холста (пиксели)</label>
                  <div className="grid3">{(["left", "top", "right", "bottom"] as const).map((k) => (
                    <div key={k}><span className="hint">{({ left: "слева", top: "сверху", right: "справа", bottom: "снизу" })[k]}</span>
                      <input className="input" type="number" step={64} min={0} value={outpaint[k]} onChange={(e) => setOutpaint({ ...outpaint, [k]: +e.target.value })} /></div>))}
                  </div>
                </div>
              )}
              <div className="field"><label>Количество вариантов: {count}</label><input type="range" min={1} max={8} value={count} onChange={(e) => setCount(+e.target.value)} /></div>

              <button className="btn ghost sm" onClick={() => setAdv(!adv)} style={{ marginBottom: 10 }}>{adv ? <ChevronDown size={15} /> : <ChevronRight size={15} />} Расширенные настройки</button>
              {adv && (
                <div className="card fade-up" style={{ marginBottom: 14 }}>
                  <div className="grid2">
                    <div className="field"><label>Ширина</label><input className="input" type="number" step={64} placeholder="авто" value={p.width} onChange={(e) => setP({ ...p, width: e.target.value })} /></div>
                    <div className="field"><label>Высота</label><input className="input" type="number" step={64} placeholder="авто" value={p.height} onChange={(e) => setP({ ...p, height: e.target.value })} /></div>
                    <div className="field"><label>Шаги</label><input className="input" type="number" placeholder="авто" value={p.steps} onChange={(e) => setP({ ...p, steps: e.target.value })} /></div>
                    <div className="field"><label>CFG Scale</label><input className="input" type="number" step={0.5} placeholder="авто" value={p.cfg} onChange={(e) => setP({ ...p, cfg: e.target.value })} /></div>
                    <div className="field"><label>Sampler</label><select className="select" value={p.sampler} onChange={(e) => setP({ ...p, sampler: e.target.value })}><option value="">авто</option>{opts?.samplers.map((s: string) => <option key={s}>{s}</option>)}</select></div>
                    <div className="field"><label>Scheduler</label><select className="select" value={p.scheduler} onChange={(e) => setP({ ...p, scheduler: e.target.value })}><option value="">авто</option>{opts?.schedulers.map((s: string) => <option key={s}>{s}</option>)}</select></div>
                    <div className="field"><label>Seed</label><input className="input" type="number" placeholder="случайный" value={p.seed} onChange={(e) => setP({ ...p, seed: e.target.value })} /></div>
                    {mode !== "txt2img" && <div className="field"><label>Сила изменения (denoise)</label><input className="input" type="number" step={0.05} min={0} max={1} placeholder="авто" value={p.denoise} onChange={(e) => setP({ ...p, denoise: e.target.value })} /></div>}
                    <div className="field"><label>VAE</label><select className="select" value={vae} onChange={(e) => setVae(e.target.value)}><option value="">встроенный</option>{opts?.vae.map((v: any) => <option key={v.id} value={v.file}>{v.name}</option>)}</select></div>
                    <div className="field"><label>Устройство</label>
                      <select className="select" value={settings?.devices?.image || "auto"} onChange={(e) => patchSettings({ devices: { image: e.target.value } })}>
                        <option value="auto">Автоматически</option><option value="cpu">Процессор (медленно)</option>
                        {(useStore.getState().bootstrap?.gpus || []).map((g: any) => <option key={g.index} value={`gpu:${g.index}`}>{g.name}</option>)}
                      </select></div>
                  </div>
                  <div className="field"><label>LoRA</label>
                    {loras.map((l, i) => (
                      <div className="row" key={i} style={{ marginBottom: 6 }}>
                        <select className="select grow" value={l.name} onChange={(e) => setLoras(loras.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))}>{opts?.loras.map((o: any) => <option key={o.id} value={o.file}>{o.name}</option>)}</select>
                        <input className="input" style={{ width: 80 }} type="number" step={0.05} value={l.strength} onChange={(e) => setLoras(loras.map((x, j) => (j === i ? { ...x, strength: +e.target.value } : x)))} />
                        <button className="icon-btn" onClick={() => setLoras(loras.filter((_, j) => j !== i))}><Trash2 size={15} /></button>
                      </div>
                    ))}
                    {opts?.loras.length ? <button className="btn sm" onClick={() => setLoras([...loras, { name: opts.loras[0].file, strength: 0.8 }])}>Добавить LoRA</button>
                      : <div className="hint">LoRA не установлены. Импортируйте .safetensors в «Библиотеке нейросетей → Импорт» (тип LoRA).</div>}
                  </div>
                  <div className="field"><label>ControlNet (контуры Canny)</label>
                    {opts?.controlnets.length ? (cn ? (
                      <div>
                        <select className="select" value={cn.name} onChange={(e) => setCn({ ...cn, name: e.target.value })}>{opts.controlnets.map((c: any) => <option key={c.id} value={c.id}>{c.name}</option>)}</select>
                        <input type="file" accept="image/*" style={{ marginTop: 8 }} onChange={(e) => setCn({ ...cn, file: e.target.files?.[0] })} />
                        <div className="row"><span className="hint">Сила {cn.strength}</span><input type="range" min={0} max={1.5} step={0.05} value={cn.strength} onChange={(e) => setCn({ ...cn, strength: +e.target.value })} /></div>
                        <button className="btn ghost sm" onClick={() => setCn(null)}>Отключить</button>
                      </div>) : <button className="btn sm" onClick={() => setCn({ name: opts.controlnets[0].id, strength: 0.8 })}>Включить ControlNet</button>)
                      : <div className="hint">Модель ControlNet не установлена.</div>}
                  </div>
                </div>
              )}
            </>
          )}
          <div className="row">
            {running ? <button className="btn grow" onClick={stop}><Square size={15} /> Остановить</button>
              : <button className="btn primary grow" onClick={run} style={{ justifyContent: "center" }}><Wand2 size={16} /> {mode === "background" ? "Обработать" : mode === "upscale" ? "Увеличить" : "Сгенерировать"}</button>}
          </div>
        </div>

        <div className="img-stage">
          <div className="preview-box">
            {running && (
              <div style={{ textAlign: "center", padding: 20, width: "100%" }}>
                {progress?.preview ? <img src={`data:image/jpeg;base64,${progress.preview}`} alt="" style={{ margin: "0 auto 12px", maxHeight: "52vh" }} /> : <div className="spinner" style={{ width: 32, height: 32, marginBottom: 12 }} />}
                <div style={{ maxWidth: 360, margin: "0 auto" }}>
                  {progress?.total ? <><Progress value={progress.step / progress.total} /><div className="muted" style={{ marginTop: 6 }}>Шаг {progress.step} из {progress.total} · {elapsed.toFixed(1)} с</div></>
                    : <div className="muted">Подготовка модели… {elapsed.toFixed(1)} с</div>}
                </div>
              </div>
            )}
            {!running && result && (
              <div style={{ width: "100%", padding: 14 }}>
                <div className="gen-images" style={{ marginTop: 0 }}>
                  {result.images.map((im: any) => { const u = fileUrl(`/api/images/file/${im.id}`); return <img key={im.id} src={u} alt="" onClick={() => setLightbox(u)} />; })}
                </div>
                <div className="row muted" style={{ marginTop: 10, fontSize: ".88em" }}>
                  <span>Время: {result.elapsed_s} с</span>
                  {result.peak_vram_mb != null && <span>· Пик VRAM: {result.peak_vram_mb} МБ</span>}
                  {result.params?.seed != null && <span>· Seed: {result.params.seed}</span>}
                  {result.params?.width && <span>· {result.params.width}×{result.params.height}</span>}
                  {result.released?.length > 0 && <span>· Выгружено: {result.released.join(", ")}</span>}
                </div>
              </div>
            )}
            {!running && !result && <div className="empty">Здесь появится результат</div>}
          </div>
          <h3 style={{ margin: "24px 0 12px" }}>Галерея</h3>
          {gallery.length === 0 ? <div className="muted">Пока пусто</div> : (
            <div className="gallery">
              {gallery.filter((g) => g.exists).map((g) => {
                const u = fileUrl(`/api/images/file/${g.id}`);
                return (
                  <div className="g" key={g.id} title={g.prompt}>
                    <img src={u} alt="" loading="lazy" onClick={() => setLightbox(u)} />
                    <div className="ops">
                      <button title="Использовать как исходное" onClick={() => useAsInput(g.id)}><Wand2 size={14} /></button>
                      <button title="Повторить промпт" onClick={() => { setPrompt(g.prompt || ""); if (g.params?.seed) setP({ ...p, seed: String(g.params.seed) }); }}><CopyIcon size={14} /></button>
                      <a href={u} download={`neoai-${g.id}.png`}><button title="Скачать"><Download size={14} /></button></a>
                      <button title="Удалить" onClick={async () => { await api(`/api/images/${g.id}`, { method: "DELETE" }); loadGallery(); }}><Trash2 size={14} /></button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
      {lightbox && <Lightbox src={lightbox} onClose={() => setLightbox(null)} />}
    </div>
  );
}

function MaskEditor({ src, canvasRef, imgRef }: { src: string; canvasRef: React.RefObject<HTMLCanvasElement>; imgRef: React.RefObject<HTMLImageElement> }) {
  const [brush, setBrush] = useState(40);
  const drawing = useRef(false);
  const onLoad = () => {
    const c = canvasRef.current, img = imgRef.current;
    if (c && img) { c.width = img.naturalWidth; c.height = img.naturalHeight; }
  };
  const draw = (e: React.PointerEvent) => {
    if (!drawing.current) return;
    const c = canvasRef.current!;
    const r = c.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * c.width, y = ((e.clientY - r.top) / r.height) * c.height;
    const ctx = c.getContext("2d")!;
    ctx.fillStyle = "white";
    ctx.beginPath();
    ctx.arc(x, y, (brush / r.width) * c.width, 0, Math.PI * 2);
    ctx.fill();
  };
  return (
    <div>
      <div className="mask-wrap">
        <img ref={imgRef} src={src} onLoad={onLoad} style={{ width: "100%", borderRadius: 12, display: "block" }} alt="" />
        <canvas ref={canvasRef} onPointerDown={(e) => { drawing.current = true; draw(e); }} onPointerMove={draw}
          onPointerUp={() => (drawing.current = false)} onPointerLeave={() => (drawing.current = false)} />
      </div>
      <div className="row" style={{ marginTop: 6 }}>
        <span className="hint">Кисть</span><input type="range" min={5} max={120} value={brush} onChange={(e) => setBrush(+e.target.value)} style={{ width: 140 }} />
        <button className="btn ghost sm" onClick={() => { const c = canvasRef.current!; c.getContext("2d")!.clearRect(0, 0, c.width, c.height); }}><Eraser size={14} /> Очистить</button>
      </div>
    </div>
  );
}
