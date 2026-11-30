import { create } from "zustand";
import { api } from "./api";

export type View = "chat" | "images" | "code" | "files" | "library" | "monitor" | "memory" | "settings";

export interface Toast { id: number; level: string; message: string }

interface State {
  ready: boolean;
  bootstrap: any;
  settings: any;
  view: View;
  sidebarCollapsed: boolean;
  chats: any[];
  chatId: string | null;
  toasts: Toast[];
  installed: any[];
  downloads: Record<string, any>;
  llmStatus: any;
  pendingActions: any[];
  setView: (v: View) => void;
  toggleSidebar: () => void;
  setChat: (id: string | null) => void;
  loadChats: (q?: string) => Promise<void>;
  loadInstalled: () => Promise<void>;
  patchSettings: (patch: any) => Promise<void>;
  toast: (message: string, level?: string) => void;
  dismiss: (id: number) => void;
}

let toastId = 1;

export const useStore = create<State>((set, get) => ({
  ready: false,
  bootstrap: null,
  settings: null,
  view: "chat",
  sidebarCollapsed: false,
  chats: [],
  chatId: null,
  toasts: [],
  installed: [],
  downloads: {},
  llmStatus: null,
  pendingActions: [],
  setView: (view) => set({ view }),
  toggleSidebar: () => set({ sidebarCollapsed: !get().sidebarCollapsed }),
  setChat: (chatId) => set({ chatId, view: "chat" }),
  loadChats: async (q) => {
    const chats = await api(`/api/chats${q ? `?q=${encodeURIComponent(q)}` : ""}`);
    set({ chats });
  },
  loadInstalled: async () => set({ installed: await api("/api/models/installed") }),
  patchSettings: async (patch) => {
    try {
      const settings = await api("/api/settings", { method: "PATCH", body: patch });
      set({ settings });
    } catch (e: any) {
      get().toast(e.message, "error");
      throw e;
    }
  },
  toast: (message, level = "info") => {
    const id = toastId++;
    set({ toasts: [...get().toasts, { id, level, message }].slice(-5) });
    setTimeout(() => get().dismiss(id), level === "error" ? 9000 : 5000);
  },
  dismiss: (id) => set({ toasts: get().toasts.filter((t) => t.id !== id) }),
}));

export const toast = (m: string, l?: string) => useStore.getState().toast(m, l);
