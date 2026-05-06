import {
  Box,
  Button,
  SpaceBetween,
  Spinner,
  StatusIndicator,
} from "@cloudscape-design/components";
import { useKeyMoments, MOMENT_TYPE_LABELS_MAP } from "@/hooks/useKeyMoments";

const TYPE_CONFIG = {
  topic_change: { color: "#0972d3", icon: "🔀", badge: "#e8f4fd" },
  notable_event: { color: "#d91515", icon: "⭐", badge: "#fdf0f0" },
  scene_cut: { color: "#6b40c4", icon: "🎬", badge: "#f4f0fd" },
  speaker_change: { color: "#037f0c", icon: "🎤", badge: "#f0fdf1" },
  highlight: { color: "#b45309", icon: "✨", badge: "#fdf6e8" },
  text_on_screen: { color: "#555", icon: "📝", badge: "#f5f5f5" },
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

const confidenceColor = (c) => {
  if (c >= 0.9) return "#037f0c";
  if (c >= 0.75) return "#b45309";
  return "#d91515";
};

const getFlowIds = (flow) => {
  const ids = [flow.id];
  for (const sub of flow.flow_collection ?? []) {
    if (sub.id && !ids.includes(sub.id)) ids.push(sub.id);
  }
  return ids;
};

const MomentCard = ({ moment }) => {
  const cfg = TYPE_CONFIG[moment.moment_type] ?? TYPE_CONFIG.highlight;
  const dur = parseFloat(moment.end_sec) - parseFloat(moment.start_sec);

  return (
    <div style={{ border: `1px solid ${cfg.color}30`, borderLeft: `4px solid ${cfg.color}`, borderRadius: "8px", padding: "12px 16px", background: cfg.badge, display: "flex", flexDirection: "column", gap: "6px" }}>
      <div style={{ display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" }}>
        <span style={{ fontSize: "18px" }}>{cfg.icon}</span>
        <span style={{ fontSize: "11px", fontWeight: 600, textTransform: "uppercase", color: cfg.color, letterSpacing: "0.5px" }}>
          {MOMENT_TYPE_LABELS_MAP[moment.moment_type] ?? moment.moment_type}
        </span>
        <span style={{ fontSize: "12px", color: "#555", marginLeft: "auto" }}>
          {fmtSec(moment.start_sec)}{dur > 0 && ` – ${fmtSec(moment.end_sec)}`}
          {dur > 0 && <span style={{ color: "#999", marginLeft: 4 }}>({dur.toFixed(1)}s)</span>}
        </span>
        <span style={{ fontSize: "11px", fontWeight: 600, color: confidenceColor(moment.confidence) }}>
          {Math.round(moment.confidence * 100)}%
        </span>
      </div>
      <div style={{ fontSize: "14px", fontWeight: 600, color: "#0d1926" }}>{moment.title}</div>
      {moment.description && <div style={{ fontSize: "13px", color: "#333", lineHeight: "1.5" }}>{moment.description}</div>}
      {moment.evidence && <div style={{ fontSize: "12px", color: "#666", fontStyle: "italic" }}>{moment.evidence}</div>}
    </div>
  );
};

const KeyMomentsTab = ({ flow, agentBaseUrl, apiKeyName, apiKeyValue }) => {
  const channelIds = getFlowIds(flow);
  const { moments, isLoading, error, mutate } = useKeyMoments(channelIds, agentBaseUrl, apiKeyName, apiKeyValue);

  if (isLoading) return <Box textAlign="center" padding="l"><Spinner /> Detecting key moments...</Box>;
  if (error) return <StatusIndicator type="error">Failed to load key moments: {error.message}</StatusIndicator>;

  if (moments.length === 0) {
    return (
      <Box textAlign="center" padding="xl" color="text-body-secondary">
        <SpaceBetween size="s" alignItems="center">
          <Box fontSize="heading-m">No key moments detected yet</Box>
          <Box>Key moments are detected automatically as new segments are processed.</Box>
          <Button onClick={mutate} iconName="refresh">Refresh</Button>
        </SpaceBetween>
      </Box>
    );
  }

  const typeCounts = moments.reduce((acc, m) => { acc[m.moment_type] = (acc[m.moment_type] ?? 0) + 1; return acc; }, {});

  return (
    <SpaceBetween size="m">
      <div style={{ display: "flex", alignItems: "center", gap: "12px", flexWrap: "wrap" }}>
        <Box fontWeight="bold">{moments.length} key moments</Box>
        {Object.entries(typeCounts).map(([type, count]) => {
          const cfg = TYPE_CONFIG[type] ?? TYPE_CONFIG.highlight;
          return (
            <span key={type} style={{ fontSize: "12px", padding: "2px 8px", borderRadius: "10px", background: cfg.badge, color: cfg.color, border: `1px solid ${cfg.color}40` }}>
              {cfg.icon} {MOMENT_TYPE_LABELS_MAP[type] ?? type} ({count})
            </span>
          );
        })}
        <Button onClick={mutate} iconName="refresh" variant="icon" />
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: "10px" }}>
        {moments.map((m) => <MomentCard key={m.moment_id} moment={m} />)}
      </div>
    </SpaceBetween>
  );
};

export default KeyMomentsTab;
