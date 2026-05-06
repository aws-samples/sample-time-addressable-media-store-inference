import {
  Box,
  Container,
  ExpandableSection,
  Header,
  Pagination,
  SpaceBetween,
  Table,
  Tabs,
  TextFilter,
} from "@cloudscape-design/components";
import { useCollection } from "@cloudscape-design/collection-hooks";
import { useFlows, deriveAgentBase } from "@/hooks/useFlows";
import { PAGE_SIZE } from "@/constants";
import useSettingsStore from "@/stores/useSettingsStore";
import FlowChatPanel from "./components/FlowChatPanel";
import SegmentAnalysisTab from "./components/SegmentAnalysisTab";
import KeyMomentsTab from "./components/KeyMomentsTab";
import ChaptersTab from "./components/ChaptersTab";

const API_KEY_NAME = "x-api-key";

const columnDefinitions = () => [
  {
    id: "flow_id",
    header: "Flow",
    cell: (item) => (
      <ExpandableSection
        headerText={`${item.label || item.flow_id} (${item.format || "multi"})`}
        variant="footer"
      >
        <SpaceBetween size="xs">
          <Box><strong>Parent Flow ID:</strong> {item.flow_id}</Box>
          <Box><strong>Source ID:</strong> {item.source_id || "—"}</Box>
          {item.description && <Box><strong>Description:</strong> {item.description}</Box>}
          {item.flow_collection?.length > 0 && (
            <Box>
              <strong>Flow Collection ({item.flow_collection.length}):</strong>
              <Table
                variant="embedded"
                columnDefinitions={[
                  { id: "id", header: "Flow ID", cell: (sub) => sub.id },
                  { id: "role", header: "Role", cell: (sub) => sub.role || "—" },
                ]}
                items={item.flow_collection}
                empty={<Box textAlign="center">No sub-flows</Box>}
              />
            </Box>
          )}
        </SpaceBetween>
      </ExpandableSection>
    ),
    width: 500,
    isRowHeader: true,
  },
  { id: "format", header: "Format", cell: (item) => item.format || "—", width: 200 },
  {
    id: "collection_count",
    header: "Sub-flows",
    cell: (item) => item.flow_collection?.length ?? 0,
    width: 100,
  },
  {
    id: "created",
    header: "Created",
    cell: (item) => item.created || "—",
    width: 200,
    sortingField: "created",
  },
];

const MLInference = () => {
  const { webhookUrl, apiKey } = useSettingsStore();
  const AGENT_BASE_URL = deriveAgentBase(webhookUrl);
  const API_KEY_VALUE = apiKey;
  const { flows, isLoading } = useFlows();

  const { items, collectionProps, filterProps, paginationProps } = useCollection(
    isLoading ? [] : flows,
    {
      filtering: {
        empty: <Box textAlign="center">No registered flows</Box>,
        noMatch: <Box textAlign="center">No flows match the filter</Box>,
      },
      pagination: { pageSize: PAGE_SIZE },
      sorting: {},
      selection: { trackBy: "flow_id" },
    }
  );

  const selectedItems = collectionProps.selectedItems ?? [];
  const currentSelection = selectedItems.length > 0 ? selectedItems[0] : null;

  // Build a flow object for the tabs — include flow_collection for channel IDs
  const selectedFlow = currentSelection
    ? {
        id: currentSelection.flow_id,
        label: currentSelection.label,
        source_id: currentSelection.source_id,
        flow_collection: currentSelection.flow_collection ?? [],
      }
    : null;

  return (
    <SpaceBetween size="l">
      <Table
        {...collectionProps}
        loading={isLoading}
        loadingText="Loading registered flows"
        columnDefinitions={columnDefinitions()}
        items={items}
        selectionType="single"
        header={
          <Header
            counter={`(${flows.length})`}
            description="Registered flows from the inference pipeline — select one to view analysis or chat"
          >
            ML Inference
          </Header>
        }
        filter={<TextFilter {...filterProps} filteringPlaceholder="Filter flows" />}
        pagination={<Pagination {...paginationProps} />}
        empty={
          <Box textAlign="center" padding="l">
            <SpaceBetween size="s">
              <b>No registered flows found</b>
              <Box>Flows are registered automatically when TAMS sends a flows/created event with a flow_collection.</Box>
            </SpaceBetween>
          </Box>
        }
      />

      {selectedFlow && AGENT_BASE_URL && (
        <Container
          header={
            <Header variant="h3" description={`Flow: ${selectedFlow.id}`}>
              {selectedFlow.label || selectedFlow.id}
            </Header>
          }
        >
          <Tabs
            tabs={[
              { id: "segments", label: "Segment Analysis", content: <SegmentAnalysisTab flow={selectedFlow} agentBaseUrl={AGENT_BASE_URL} apiKeyName={API_KEY_NAME} apiKeyValue={API_KEY_VALUE} /> },
              { id: "chapters", label: "Chapters", content: <ChaptersTab flow={selectedFlow} agentBaseUrl={AGENT_BASE_URL} apiKeyName={API_KEY_NAME} apiKeyValue={API_KEY_VALUE} /> },
              { id: "moments", label: "Key Moments", content: <KeyMomentsTab flow={selectedFlow} agentBaseUrl={AGENT_BASE_URL} apiKeyName={API_KEY_NAME} apiKeyValue={API_KEY_VALUE} /> },
              { id: "chat", label: "Agent Chat", content: <FlowChatPanel flow={selectedFlow} agentBaseUrl={AGENT_BASE_URL} apiKeyName={API_KEY_NAME} apiKeyValue={API_KEY_VALUE} /> },
            ]}
          />
        </Container>
      )}

      {selectedFlow && !AGENT_BASE_URL && (
        <Box textAlign="center" padding="l" color="text-body-secondary">
          Inference endpoint not configured. Set VITE_APP_INFERENCE_WEBHOOK_URL in .env.local.
        </Box>
      )}
    </SpaceBetween>
  );
};

export default MLInference;
