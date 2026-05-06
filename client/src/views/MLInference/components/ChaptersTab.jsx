import {
  Box,
  Button,
  SpaceBetween,
  Spinner,
  StatusIndicator,
} from "@cloudscape-design/components";
import { useChapters } from "@/hooks/useChapters";

const STATUS_CONFIG = {
  finalized: { color: "#037f0c", icon: "✅", badge: "#f0fdf1", label: "Finalized" },
  open: { color: "#0972d3", icon: "🔵", badge: "#e8f4fd", label: "Open" },
  building: { color: "#b45309", icon: "🔨", badge: "#fdf6e8", label: "Building" },
};

const fmtSec = (sec) => {
  const s = parseFloat(sec ?? 0);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = Math.floor(s % 60);
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(ss).padStart(2, "0")}`
    : `${m}:${String(ss).padStart(2, "0")}`;
};

const getFlowIds = (flow) => {
  const ids = [flow.id];
  for (const sub of flow.flow_collection ?? []) {
    if (sub.id && !ids.includes(sub.id)) ids.push(sub.id);
  }
  return ids;
};

const ChapterCard = ({ chapter }) => {
  const cfg = STATUS_CONFIG[chapter.status] ?? STATUS_CONFIG.open;
  const dur = parseFloat(chapter.end_sec ?? 0) - parseFloat(chapter.start_sec ?? 0);

  return (
    <div style={{ border: `1px solid ${cfg.color}30`, borderLeft: `4px solid ${cfg.color}`, borderRadius: "8px", padding: "12px 16px", background: cfg.badge, display: "flex", flexDirection: "column", gap: "6px" }}>
      <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
        <span style={{ fontSize: "16px" }}>{cfg.icon}</span>
        <span style={{ fontSize: "11px", fontWeight: 600, textTransform: "uppercase", color: cfg.color, letterSpacing: "0.5px" }}>{chapter.chapter_id}</span>
        <span style={{ fontSize: "11px", color: "#666", background: "#fff", padding: "1px 6px", borderRadius: "8px", border: "1px solid #ddd" }}>{cfg.label}</span>
        <span style={{ fontSize: "12px", color: "#555", marginLeft: "auto" }}>
          {chapter.start_fmt || fmtSec(chapter.start_sec)} – {chapter.end_fmt || fmtSec(chapter.end_sec)}
          <span style={{ color: "#999", marginLeft: 4 }}>({dur > 0 ? `${dur.toFixed(1)}s` : "—"})</span>
        </span>
        {chapter.segment_count > 0 && <span style={{ fontSize: "11px", color: "#888" }}>{chapter.segment_count} seg{chapter.segment_count > 1 ? "s" : ""}</span>}
      </div>
      <div style={{ fontSize: "14px", fontWeight: 600, color: "#0d1926" }}>{chapter.title}</div>
      {chapter.description && <div style={{ fontSize: "13px", color: "#333", lineHeight: "1.5" }}>{chapter.description}</div>}
    </div>
  );
};

const ChaptersTab = ({ flow, agentBaseUrl, apiKeyName, apiKeyValue }) => {
  const channelIds = getFlowIds(flow);
  const { chapters, isLoading, error, mutate } = useChapters(channelIds, agentBaseUrl, apiKeyName, apiKeyValue);

  if (isLoading) return <Box textAlign="center" padding="l"><Spinner /> Loading chapters...</Box>;
  if (error) return <StatusIndicator type="error">Failed to load chapters: {error.message}</StatusIndicator>;

  if (chapters.length === 0) {
    return (
      <Box textAlign="center" padding="xl" color="text-body-secondary">
        <SpaceBetween size="s" alignItems="center">
          <Box fontSize="heading-m">No chapters detected yet</Box>
          <Box>Chapters are generated automatically as segments are processed.</Box>
          <Button onClick={mutate} iconName="refresh">Refresh</Button>
        </SpaceBetween>
      </Box>
    );
  }

  const finalized = chapters.filter((c) => c.status === "finalized").length;

  return (
    <SpaceBetween size="m">
      <div style={{ display: "flex", alignItems: "center", gap: "12px", flexWrap: "wrap" }}>
        <Box fontWeight="bold">{chapters.length} chapters</Box>
        <span style={{ fontSize: "12px", color: "#037f0c" }}>✅ {finalized} finalized</span>
        {chapters.length - finalized > 0 && <span style={{ fontSize: "12px", color: "#0972d3" }}>🔵 {chapters.length - finalized} open</span>}
        <Button onClick={mutate} iconName="refresh" variant="icon" />
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
        {chapters.map((ch) => <ChapterCard key={ch.chapter_id} chapter={ch} />)}
      </div>
    </SpaceBetween>
  );
};

export default ChaptersTab;
