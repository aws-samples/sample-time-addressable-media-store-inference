import useSWR from "swr";

export const useChapters = (channelIds, agentBaseUrl, apiKeyName, apiKeyValue) => {
  const key = channelIds?.length && agentBaseUrl
    ? ["chapters", agentBaseUrl, ...channelIds]
    : null;

  const { data, error, isLoading, mutate } = useSWR(
    key,
    async () => {
      const headers = {};
      if (apiKeyName && apiKeyValue) headers[apiKeyName] = apiKeyValue;
      const resp = await fetch(`${agentBaseUrl}/chapters?channel_ids=${channelIds.join(",")}`, {
        method: "GET",
        headers,
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const json = await resp.json();
      return json.chapters ?? [];
    },
    { refreshInterval: 20000 }
  );

  return { chapters: data ?? [], isLoading, error, mutate };
};
