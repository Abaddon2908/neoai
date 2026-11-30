import { api, fileUrl } from "./api";
import { useStore } from "./store";

export async function listAudioDevices(): Promise<{ inputs: MediaDeviceInfo[]; outputs: MediaDeviceInfo[] }> {
  try {
    // запрос разрешения нужен, чтобы получить названия устройств
    const s = await navigator.mediaDevices.getUserMedia({ audio: true });
    s.getTracks().forEach((t) => t.stop());
  } catch { /* нет доступа — вернём то, что есть */ }
  const devs = await navigator.mediaDevices.enumerateDevices();
  return { inputs: devs.filter((d) => d.kind === "audioinput"), outputs: devs.filter((d) => d.kind === "audiooutput") };
}

export class Recorder {
  private rec: MediaRecorder | null = null;
  private stream: MediaStream | null = null;
  private chunks: Blob[] = [];
  private ctx: AudioContext | null = null;
  private raf = 0;
  level = 0;

  async start(opts: { onSilence?: () => void; silenceMs?: number } = {}) {
    const deviceId = useStore.getState().settings?.voice?.input_device;
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { deviceId: deviceId ? { exact: deviceId } : undefined, echoCancellation: true, noiseSuppression: true },
    });
    const mime = MediaRecorder.isTypeSupported("audio/webm;codecs=opus") ? "audio/webm;codecs=opus" : "";
    this.rec = new MediaRecorder(this.stream, mime ? { mimeType: mime } : undefined);
    this.chunks = [];
    this.rec.ondataavailable = (e) => e.data.size && this.chunks.push(e.data);
    this.rec.start(250);
    if (opts.onSilence) this.watchSilence(opts.onSilence, opts.silenceMs ?? 1400);
  }

  private watchSilence(cb: () => void, ms: number) {
    this.ctx = new AudioContext();
    const src = this.ctx.createMediaStreamSource(this.stream!);
    const an = this.ctx.createAnalyser();
    an.fftSize = 1024;
    src.connect(an);
    const buf = new Float32Array(an.fftSize);
    let spoke = false;
    let quietSince = performance.now();
    const started = performance.now();
    const tick = () => {
      an.getFloatTimeDomainData(buf);
      let sum = 0;
      for (const v of buf) sum += v * v;
      this.level = Math.sqrt(sum / buf.length);
      const now = performance.now();
      if (this.level > 0.02) { spoke = true; quietSince = now; }
      if ((spoke && now - quietSince > ms) || now - started > 60000) { cb(); return; }
      this.raf = requestAnimationFrame(tick);
    };
    tick();
  }

  async stop(): Promise<Blob> {
    cancelAnimationFrame(this.raf);
    this.ctx?.close().catch(() => {});
    if (!this.rec) return new Blob();
    const rec = this.rec;
    const done = new Promise<void>((r) => (rec.onstop = () => r()));
    rec.stop();
    await done;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.rec = null;
    return new Blob(this.chunks, { type: rec.mimeType || "audio/webm" });
  }
}

export async function transcribe(blob: Blob): Promise<string> {
  const fd = new FormData();
  fd.append("file", blob, "voice.webm");
  const lang = useStore.getState().settings?.voice?.language;
  if (lang && lang !== "auto") fd.append("language", lang);
  const r = await api("/api/voice/transcribe", { form: fd });
  return r.text as string;
}

let current: HTMLAudioElement | null = null;

export function stopSpeaking() {
  current?.pause();
  current = null;
}

export async function speak(text: string): Promise<void> {
  stopSpeaking();
  const v = useStore.getState().settings?.voice || {};
  const r: Response = await api("/api/voice/speak", { body: { text, voice: v.tts_voice || null, speed: v.tts_speed }, raw: true });
  const url = URL.createObjectURL(await r.blob());
  const audio = new Audio(url);
  audio.volume = Math.max(0, Math.min(1, v.tts_volume ?? 1));
  if (v.output_device && (audio as any).setSinkId) {
    try { await (audio as any).setSinkId(v.output_device); } catch { /* устройство недоступно */ }
  }
  current = audio;
  await audio.play();
  await new Promise<void>((res) => { audio.onended = () => res(); audio.onpause = () => res(); });
  URL.revokeObjectURL(url);
}

export const audioUrl = fileUrl;
