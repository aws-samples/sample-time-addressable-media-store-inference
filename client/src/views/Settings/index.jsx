import { useState } from "react";
import {
  Box,
  Button,
  Container,
  FormField,
  Header,
  Input,
  SpaceBetween,
} from "@cloudscape-design/components";
import useSettingsStore from "@/stores/useSettingsStore";
import useAlertsStore from "@/stores/useAlertsStore";

const Settings = () => {
  const { webhookUrl, apiKey, save } = useSettingsStore();
  const addAlertItem = useAlertsStore((state) => state.addAlertItem);
  const delAlertItem = useAlertsStore((state) => state.delAlertItem);

  const [url, setUrl] = useState(webhookUrl);
  const [key, setKey] = useState(apiKey);

  const handleSave = () => {
    save(url.trim(), key.trim());
    const id = crypto.randomUUID();
    addAlertItem({
      type: "success",
      dismissible: true,
      dismissLabel: "Dismiss",
      content: "Settings saved. Refresh the page for changes to take effect.",
      id,
      onDismiss: () => delAlertItem(id),
    });
  };

  return (
    <Container header={<Header variant="h1">Settings</Header>}>
      <SpaceBetween size="l">
        <FormField
          label="Inference Webhook URL"
          description="The TAMS inference server webhook endpoint (e.g. https://xxx.execute-api.us-east-1.amazonaws.com/prod/webhook)"
        >
          <Input
            value={url}
            onChange={({ detail }) => setUrl(detail.value)}
            placeholder="https://xxx.execute-api.us-east-1.amazonaws.com/prod/webhook"
            type="url"
          />
        </FormField>

        <FormField
          label="API Key"
          description="The x-api-key value for authenticating with the inference server"
        >
          <Input
            value={key}
            onChange={({ detail }) => setKey(detail.value)}
            placeholder="your-api-key"
            type="password"
          />
        </FormField>

        <Box>
          <Button variant="primary" onClick={handleSave}>
            Save Settings
          </Button>
        </Box>
      </SpaceBetween>
    </Container>
  );
};

export default Settings;
