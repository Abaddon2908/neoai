import { ReactNode, useEffect } from "react";
import { X } from "lucide-react";
import { useStore } from "../store";

export function Toggle({ on, onChange, disabled, title }: { on: boolean; onChange: (v: boolean) => void; disabled?: boolean; title?: string }) {
  return (
    <button type="button" title={title} className={`toggle ${on ? "on" : ""}`} disabled={disabled}
      onClick={() => onChange(!on)} role="switch" aria-checked={on} />
  );
}

export function SettingRow({ title, desc, children }: { title: string; desc?: ReactNode; children: ReactNode }) {
  return (
    <div className="setting-row">
      <div className="grow">
        <div className="t">{title}</div>
        {desc && <div className="d">{desc}</div>}
      </div>
      <div>{children}</div>
    </div>
  );
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="modal-bg" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? "wide" : ""}`}>
        <div className="row" style={{ marginBottom: 8 }}>
          <h2 className="grow" style={{ margin: 0 }}>{title}</h2>
          <button className="icon-btn" onClick={onClose} aria-label="Закрыть"><X size={18} /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function Toasts() {
  const { toasts, dismiss } = useStore();
  return (
    <div className="toasts">
      {toasts.map((t) => (
        <div key={t.id} className={`toast ${t.level}`} onClick={() => dismiss(t.id)}>{t.message}</div>
      ))}
    </div>
  );
}

export function Spark({ data, max, color = "var(--accent)" }: { data: (number | null)[]; max?: number; color?: string }) {
  // ведущие пустые значения отбрасываются: в первые секунды график занимает всю ширину, а не точку в углу
  const first = data.findIndex((v) => v != null);
  const vals = first < 0 ? [] : data.slice(first);
  const known = vals.filter((v): v is number => v != null);
  if (known.length < 2) return <svg className="spark" />;
  const m = max ?? Math.max(...known, 1);
  const w = 300, h = 56;
  const pts = vals.map((v, i) => (v == null ? null : [(i / (vals.length - 1)) * w, h - (Math.min(v, m) / m) * (h - 4) - 2]));
  const line = pts.filter(Boolean).map((p, i) => `${i ? "L" : "M"}${p![0].toFixed(1)},${p![1].toFixed(1)}`).join(" ");
  const p0 = pts.find(Boolean)!, p1 = [...pts].reverse().find(Boolean)!;
  return (
    <svg className="spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none">
      <path d={`${line} L${p1[0]},${h} L${p0[0]},${h} Z`} fill={color} opacity={0.12} />
      <path d={line} fill="none" stroke={color} strokeWidth={2} vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function Progress({ value }: { value: number | null | undefined }) {
  return <div className="progress"><div style={{ width: `${Math.round((value || 0) * 100)}%` }} /></div>;
}

export function Diff({ text }: { text: string }) {
  return (
    <div className="diff mono">
      {text.split("\n").map((l, i) => (
        <div key={i} className={l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : l.startsWith("@@") ? "hunk" : ""}>{l || " "}</div>
      ))}
    </div>
  );
}

export function Lightbox({ src, onClose }: { src: string; onClose: () => void }) {
  return <div className="lightbox" onClick={onClose}><img src={src} alt="" /></div>;
}
