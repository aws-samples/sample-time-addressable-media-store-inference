import { create } from "zustand";

const STORAGE_KEY = "tams-inference-settings";

const loadSettings = () => {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    return stored ? JSON.parse(stored) : {};
  } catch {
    return {};
  }
};

const useSettingsStore = create((set, get) => ({
  webhookUrl: loadSettings().webhookUrl || import.meta.env.VITE_APP_INFERENCE_WEBHOOK_URL || "",
  apiKey: loadSettings().apiKey || import.meta.env.VITE_APP_INFERENCE_API_KEY || "",

  setWebhookUrl: (webhookUrl) => {
    set({ webhookUrl });
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...get(), webhookUrl }));
  },
  setApiKey: (apiKey) => {
    set({ apiKey });
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ ...get(), apiKey }));
  },
  save: (webhookUrl, apiKey) => {
    set({ webhookUrl, apiKey });
    localStorage.setItem(STORAGE_KEY, JSON.stringify({ webhookUrl, apiKey }));
  },
}));

export default useSettingsStore;
