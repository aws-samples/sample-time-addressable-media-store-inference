import {
  Box,
  ExpandableSection,
  Pagination,
  SpaceBetween,
  Spinner,
  StatusIndicator,
  Table,
  TextFilter,
} from "@cloudscape-design/components";
import { useCollection } from "@cloudscape-design/collection-hooks";
import { useSegmentInferences } from "@/hooks/useSegmentInferences";

const fmtSec = (sec) => {
  if (sec == null) return "?";
  const s = parseFloat(sec);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = Math.floor(s % 60);
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(ss).padStart(2, "0")}`
    : `${m}:${String(ss).padStart(2, "0")}`;
};

const sentimentType = (s) =>
  ({ positive: "success", negative: "error", neutral: "info" }[s] ?? "info");

const columnDefinitions = [
  {
    id: "segment_id", header: "Segment ID", width: 200,
    cell: (item) => <Box fontSize="body-s" color="text-body-secondary">{item.segment_id?.split("/").pop() ?? item.segment_key ?? "-"}</Box>,
  },
  { id: "start", header: "Start", width: 90, sortingField: "stream_start_sec", cell: (item) => item.stream_start_fmt || fmtSec(item.stream_start_sec) },
  { id: "end", header: "End", width: 90, cell: (item) => item.stream_end_fmt || fmtSec(item.stream_end_sec) },
  { id: "duration", header: "Duration", width: 80, sortingField: "duration_seconds", cell: (item) => `${parseFloat(item.duration_seconds ?? 0).toFixed(1)}s` },
  { id: "inference_time", header: "Inference time", width: 110, sortingField: "inference_duration_sec", cell: (item) => item.inference_duration_sec ? `${parseFloat(item.inference_duration_sec).toFixed(1)}s` : "-" },
  { id: "type", header: "Type", width: 120, sortingField: "fused_content_type", cell: (item) => item.fused_content_type ?? "-" },
  {
    id: "sentiment", header: "Sentiment", width: 110,
    cell: (item) => <StatusIndicator type={sentimentType(item.fused_sentiment)}>{item.fused_sentiment ?? "-"}</StatusIndicator>,
  },
  {
    id: "transition", header: "Transition", width: 120,
    cell: (item) => item.topic_transition
      ? <StatusIndicator type="warning">Topic change</StatusIndicator>
      : <StatusIndicator type="success">Continuous</StatusIndicator>,
  },
  {
    id: "understanding", header: "Understanding", minWidth: 260,
    cell: (item) => (
      <ExpandableSection headerText={item.fused_summary?.slice(0, 60) + (item.fused_summary?.length > 60 ? "…" : "") || "—"}>
        <SpaceBetween size="xs">
          {item.fused_summary && <Box><strong>Summary:</strong> {item.fused_summary}</Box>}
          {item.transcript && <Box><strong>Transcript:</strong> {item.transcript}</Box>}
          {item.audio_topics?.length > 0 && <Box><strong>Topics:</strong> {item.audio_topics.join(", ")}</Box>}
          {item.topic_transition_reason && <Box><strong>Transition:</strong> {item.topic_transition_reason}</Box>}
          {item.visual_frames?.length > 0 && (
            <Box>
              <strong>Frames ({item.visual_frames.length}):</strong>
              {item.visual_frames.map((f, i) => (
                <Box key={i} padding={{ left: "m" }} fontSize="body-s">
                  @{f.abs_time_sec}s{f.scene_change && <span style={{ color: "#d91515", marginLeft: 4 }}>⚡ scene cut</span>}
                  {" — "}{f.description}
                  {f.text_on_screen && <span style={{ color: "#555" }}> | "{f.text_on_screen}"</span>}
                </Box>
              ))}
            </Box>
          )}
        </SpaceBetween>
      </ExpandableSection>
    ),
  },
];

const getFlowIds = (flow) => {
  const ids = [flow.id];
  for (const sub of flow.flow_collection ?? []) {
    if (sub.id && !ids.includes(sub.id)) ids.push(sub.id);
  }
  return ids;
};

const SegmentAnalysisTab = ({ flow, agentBaseUrl, apiKeyName, apiKeyValue }) => {
  const channelIds = getFlowIds(flow);
  const { segments, isLoading, error } = useSegmentInferences(channelIds, agentBaseUrl, apiKeyName, apiKeyValue);

  const { items, collectionProps, filterProps, paginationProps } = useCollection(
    segments,
    {
      filtering: {
        empty: <Box textAlign="center">No segments analysed yet</Box>,
        noMatch: <Box textAlign="center">No segments match the filter</Box>,
      },
      pagination: { pageSize: 10 },
      sorting: { defaultState: { sortingColumn: { sortingField: "stream_start_sec" }, isDescending: true } },
    }
  );

  if (isLoading) return <Box textAlign="center" padding="l"><Spinner /> Loading segment inferences...</Box>;
  if (error) return <StatusIndicator type="error">Failed to load segment inferences: {error.message}</StatusIndicator>;

  return (
    <Table
      {...collectionProps}
      columnDefinitions={columnDefinitions}
      items={items}
      loadingText="Loading segments"
      variant="embedded"
      stripedRows
      header={<Box><strong>{segments.length} segments analysed</strong>{" · "}<span style={{ fontSize: "12px", color: "#666" }}>{channelIds.length} flow{channelIds.length > 1 ? "s" : ""}</span></Box>}
      filter={<TextFilter {...filterProps} filteringPlaceholder="Filter by type, sentiment, transcript..." />}
      pagination={<Pagination {...paginationProps} />}
      empty={<Box textAlign="center" padding="l">No segments have been analysed for this flow yet.</Box>}
    />
  );
};

export default SegmentAnalysisTab;
