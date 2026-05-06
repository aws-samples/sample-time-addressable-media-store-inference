import useSWR from "swr";
import useSettingsStore from "@/stores/useSettingsStore";

/**
 * Derives the agent base URL from the webhook URL.
 * e.g. https://xxx.execute-api.../prod/webhook → https://xxx.execute-api.../prod/agent
 */
export const deriveAgentBase = (webhookUrl) => {
  if (!webhookUrl) return null;
  try {
    const url = new URL(webhookUrl);
    const parts = url.pathname.split("/").filter(Boolean);
    parts.pop();
    parts.push("agent");
    url.pathname = "/" + parts.join("/");
    return url.toString().replace(/\/$/, "");
  } catch {
    return null;
  }
};

export const useFlows = () => {
  const { webhookUrl, apiKey } = useSettingsStore();
  const agentBaseUrl = deriveAgentBase(webhookUrl);

  const { data, error, isLoading, mutate } = useSWR(
    agentBaseUrl ? ["agent-flows", agentBaseUrl] : null,
    async () => {
      const headers = {};
      if (apiKey) headers["x-api-key"] = apiKey;
      const resp = await fetch(`${agentBaseUrl}/flows`, {
        method: "GET",
        headers,
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const json = await resp.json();
      return json.flows ?? [];
    },
    { refreshInterval: 10000 }
  );

  return { flows: data ?? [], isLoading, error, mutate };
};
