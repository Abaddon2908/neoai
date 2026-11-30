import { useEffect, useRef, useState } from "react";
import { api, fmtMB } from "../api";
import { Spark } from "../components/ui";
import { toast } from "../store";

const N = 90;
type Hist = Record<string, (number | null)[]>;
const push = (h: Hist, k: string, v: number | null | undefined) => { h[k] = [...(h[k] || Array(N).fill(null)), v ?? null].slice(-N); };
const na = (v: any, unit = "") => (v == null ? <span className="muted">н/д</span> : <>{v}<small> {unit}</small></>);

export function MonitorView() {
  const [m, setM] = useState<any>(null);
  const hist = useRef<Hist>({});
  const [, force] = useState(0);
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    const tick = async () => {
      try {
        const r = await api("/api/monitor");
        if (!alive) return;
        const h = hist.current;
        r.hardware.gpus.forEach((g: any) => {
          push(h, `gpu${g.index}_util`, g.utilization_pct);
          push(h, `gpu${g.index}_vram`, g.vram_used_mb);
          push(h, `gpu${g.index}_temp`, g.temperature_c);
          push(h, `gpu${g.index}_power`, g.power_w);
        });
        push(h, "cpu", r.hardware.cpu_percent);
        push(h, "ram", r.hardware.ram_used_mb);
        push(h, "tps", r.llm.stats?.last_tps);
        setM(r);
        setErr("");
        force((x) => x + 1);
      } catch (e: any) { setErr(e.message); }
    };
    tick();
    const id = setInterval(tick, 1000);
    return () => { alive = false; clearInterval(id); };
  }, []);

  if (!m) return <div className="view"><div className="view-pad">{err ? <div className="card">{err}</div> : <span className="spinner" />}</div></div>;
  const hw = m.hardware, st = hw.static, h = hist.current, llm = m.llm;

  return (
    <div className="view"><div className="view-pad">
      <h1 className="view-title">Мониторинг оборудования</h1>
      <p className="view-sub">Обновление раз в секунду. {hw.nvml ? "Данные GPU получены через NVIDIA NVML." : "NVML недоступен — показатели GPU не отображаются (установите драйвер NVIDIA)."}</p>

      {hw.gpus.map((g: any) => (
        <div key={g.index} style={{ marginBottom: 22 }}>
          <div className="row" style={{ marginBottom: 10 }}>
            <h3 style={{ margin: 0 }}>GPU {g.index}: {g.name}</h3>
            {g.architecture && <span className="badge accent">{g.architecture}</span>}
            {g.compute_capability && <span className="badge">CC {g.compute_capability}</span>}
          </div>
          <div className="grid3">
            <div className="metric"><div className="k"><span>Загрузка GPU</span></div><div className="v">{na(g.utilization_pct, "%")}</div><Spark data={h[`gpu${g.index}_util`] || []} max={100} /></div>
            <div className="metric"><div className="k"><span>Видеопамять</span><span>{fmtMB(g.vram_total_mb)}</span></div>
              <div className="v">{g.vram_used_mb == null ? na(null) : <>{fmtMB(g.vram_used_mb)}<small> свободно {fmtMB(g.vram_free_mb)}</small></>}</div>
              <Spark data={h[`gpu${g.index}_vram`] || []} max={g.vram_total_mb || undefined} /></div>
            <div className="metric"><div className="k"><span>Температура</span></div><div className="v">{na(g.temperature_c, "°C")}</div><Spark data={h[`gpu${g.index}_temp`] || []} max={100} color="var(--warn)" /></div>
            <div className="metric"><div className="k"><span>Энергопотребление</span><span>{g.power_limit_w ? `лимит ${g.power_limit_w} Вт` : ""}</span></div><div className="v">{na(g.power_w, "Вт")}</div><Spark data={h[`gpu${g.index}_power`] || []} max={g.power_limit_w || undefined} color="var(--ok)" /></div>
          </div>
          <div className="card" style={{ marginTop: 12 }}>
            <table className="t"><tbody>
              <tr><td className="muted">Частота ядра / памяти</td><td>{g.clock_graphics_mhz ?? "н/д"} / {g.clock_memory_mhz ?? "н/д"} МГц (макс. SM {g.clock_sm_max_mhz ?? "н/д"})</td></tr>
              <tr><td className="muted">Вентилятор</td><td>{g.fan_pct != null ? `${g.fan_pct}%` : "н/д"}</td></tr>
              <tr><td className="muted">PCIe</td><td>{g.pcie_gen ? `Gen ${g.pcie_gen} x${g.pcie_width}` : "н/д"}</td></tr>
              <tr><td className="muted">Технологии</td><td>{g.features.join(" · ") || "н/д"}</td></tr>
            </tbody></table>
          </div>
        </div>
      ))}
      {hw.gpus.length === 0 && <div className="card" style={{ marginBottom: 20 }}>Видеокарты NVIDIA не обнаружены. Вычисления будут выполняться на процессоре.</div>}

      <div className="grid3" style={{ marginBottom: 22 }}>
        <div className="metric"><div className="k"><span>Процессор</span><span>{hw.cpu_mhz ? `${hw.cpu_mhz} МГц` : ""}</span></div><div className="v">{hw.cpu_percent}<small> %</small></div><Spark data={h.cpu || []} max={100} /></div>
        <div className="metric"><div className="k"><span>Оперативная память</span><span>{fmtMB(hw.ram_total_mb)}</span></div><div className="v">{fmtMB(hw.ram_used_mb)}<small> доступно {fmtMB(hw.ram_available_mb)}</small></div><Spark data={h.ram || []} max={hw.ram_total_mb} /></div>
        <div className="metric"><div className="k"><span>Скорость генерации</span></div><div className="v">{na(llm.stats?.last_tps, "ток/с")}</div><Spark data={h.tps || []} color="var(--ok)" /></div>
      </div>

      <div className="grid2">
        <div className="card">
          <h3>Языковая модель</h3>
          <table className="t"><tbody>
            <tr><td className="muted">Загружена</td><td>{llm.loaded ? llm.model_name : "нет"}</td></tr>
            <tr><td className="muted">Устройство</td><td>{llm.params ? `${llm.params.device}, слоёв на GPU: ${Math.min(llm.params.n_gpu_layers, llm.params.n_layers_total)}/${llm.params.n_layers_total}` : "—"}</td></tr>
            <tr><td className="muted">Контекст</td><td>{llm.params?.ctx_size ?? "—"} токенов, KV {llm.params?.kv_cache_type ?? "—"}</td></tr>
            <tr><td className="muted">Оценка VRAM / RAM процесса</td><td>{llm.params ? `≈${fmtMB(llm.params.est_vram_mb)}` : "—"} / {fmtMB(llm.process_rss_mb)}</td></tr>
            <tr><td className="muted">Время последнего запроса</td><td>{llm.stats?.last_latency_s != null ? `${llm.stats.last_latency_s} с` : "—"}</td></tr>
            <tr><td className="muted">Обработка промпта</td><td>{llm.stats?.last_prompt_tps != null ? `${llm.stats.last_prompt_tps} ток/с` : "—"}</td></tr>
          </tbody></table>
          {llm.params?.notes?.length > 0 && <div className="hint" style={{ marginTop: 8 }}>{llm.params.notes.join(" · ")}</div>}
          {llm.loaded && <button className="btn sm" style={{ marginTop: 10 }} onClick={() => api("/api/llm/unload", { method: "POST" }).then(() => toast("Модель выгружена из памяти", "success"))}>Выгрузить модель</button>}
        </div>
        <div className="card">
          <h3>Система</h3>
          <table className="t"><tbody>
            <tr><td className="muted">Процессор</td><td>{st.cpu_name} ({st.cpu_cores_physical} ядер / {st.cpu_cores_logical} потоков)</td></tr>
            <tr><td className="muted">Инструкции CPU</td><td>{st.cpu_features?.join(", ") || "н/д"}</td></tr>
            <tr><td className="muted">Драйвер NVIDIA</td><td>{hw.driver_version ?? "н/д"}{hw.cuda_driver_version ? ` (CUDA ${hw.cuda_driver_version})` : ""}</td></tr>
            <tr><td className="muted">ОС</td><td>{st.os}</td></tr>
            <tr><td className="muted">Диск (папка моделей)</td><td>{hw.disk ? `${fmtMB(hw.disk.free_mb)} свободно из ${fmtMB(hw.disk.total_mb)}` : "н/д"}</td></tr>
            <tr><td className="muted">Генератор изображений</td><td>{m.comfy_running ? "запущен" : "не запущен"}{m.image_job ? " · выполняется задание" : ""}</td></tr>
            <tr><td className="muted">Модели в GPU</td><td>{Object.values(m.gpu_holders).filter((x: any) => x.gpu != null).map((x: any) => x.label).join(", ") || "—"}</td></tr>
          </tbody></table>
        </div>
      </div>
    </div></div>
  );
}
