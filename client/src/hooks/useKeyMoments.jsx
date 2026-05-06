import useSWR from "swr";

export const MOMENT_TYPE_LABELS_MAP = {
  topic_change: "Topic Change",
  notable_event: "Notable Event",
  scene_cut: "Scene Cut",
  speaker_change: "Speaker Change",
  highlight: "Highlight",
  text_on_screen: "Text on Screen",
};

export const useKeyMoments = (channelIds, agentBaseUrl, apiKeyName, apiKeyValue) => {
  const key = channelIds?.length && agentBaseUrl
    ? ["key-moments", agentBaseUrl, ...channelIds]
    : null;

  const { data, error, isLoading, mutate } = useSWR(
    key,
    async () => {
      const headers = {};
      if (apiKeyName && apiKeyValue) headers[apiKeyName] = apiKeyValue;
      const resp = await fetch(`${agentBaseUrl}/moments?channel_ids=${channelIds.join(",")}`, {
        method: "GET",
        headers,
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const json = await resp.json();
      return json.moments ?? [];
    },
    { refreshInterval: 20000 }
  );

  return { moments: data ?? [], isLoading, error, mutate };
};
