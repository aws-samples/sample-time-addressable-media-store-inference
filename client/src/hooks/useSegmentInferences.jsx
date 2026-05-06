import useSWR from "swr";

export const useSegmentInferences = (channelIds, agentBaseUrl, apiKeyName, apiKeyValue) => {
  const key = channelIds?.length && agentBaseUrl
    ? ["segment-inferences", agentBaseUrl, ...channelIds]
    : null;

  const { data, error, isLoading } = useSWR(
    key,
    async () => {
      const headers = {};
      if (apiKeyName && apiKeyValue) headers[apiKeyName] = apiKeyValue;
      const resp = await fetch(`${agentBaseUrl}/segments?channel_ids=${channelIds.join(",")}`, {
        method: "GET",
        headers,
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const json = await resp.json();
      return json.segments ?? [];
    },
    { refreshInterval: 15000 }
  );

  return { segments: data ?? [], isLoading, error };
};
