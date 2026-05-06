import { useEffect, useRef, useState } from "react";
import {
  Box,
  Button,
  FormField,
  Input,
  SpaceBetween,
  Spinner,
} from "@cloudscape-design/components";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

const getFlowIds = (flow) => {
  const ids = [flow.id];
  for (const sub of flow.flow_collection ?? []) {
    if (sub.id && !ids.includes(sub.id)) ids.push(sub.id);
  }
  return ids;
};

const callQaAgent = async (flow, question, agentBaseUrl, apiKeyName, apiKeyValue) => {
  const channelIds = getFlowIds(flow);
  const resp = await fetch(`${agentBaseUrl}/qa`, {
    method: "POST",
    headers: { "Content-Type": "application/json", [apiKeyName]: apiKeyValue },
    body: JSON.stringify({ channel_ids: channelIds, question }),
  });
  const data = await resp.json();
  if (!resp.ok) throw new Error(data.error || data.message || "QA agent error");
  return { answer: data.answer };
};

const Message = ({ msg }) => {
  const isUser = msg.role === "user";
  return (
    <div style={{
      alignSelf: isUser ? "flex-end" : "flex-start",
      maxWidth: "85%",
      background: isUser ? "#0972d3" : "#f4f4f4",
      color: isUser ? "#fff" : "#000",
      borderRadius: "8px",
      padding: "10px 14px",
      fontSize: "14px",
      lineHeight: "1.6",
      wordBreak: "break-word",
    }}>
      {isUser ? (
        <span style={{ whiteSpace: "pre-wrap" }}>{msg.content}</span>
      ) : (
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content}</ReactMarkdown>
      )}
    </div>
  );
};

const FlowChatPanel = ({ flow, agentBaseUrl, apiKeyName, apiKeyValue }) => {
  const channelIds = getFlowIds(flow);

  const [messages, setMessages] = useState([{
    role: "assistant",
    content: `Hi! I'm your AI agent for **${flow.label || flow.id}**.\n\nConnected to flow${channelIds.length > 1 ? "s" : ""}: \`${channelIds.join(", ")}\`.\nAsk me anything — topics, people, sentiment, what was said, or what happened at a specific time.`,
  }]);
  const [input, setInput] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const bottomRef = useRef(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const handleSend = async () => {
    const text = input.trim();
    if (!text || isLoading) return;
    setMessages((prev) => [...prev, { role: "user", content: text }]);
    setInput("");
    setIsLoading(true);
    try {
      const { answer } = await callQaAgent(flow, text, agentBaseUrl, apiKeyName, apiKeyValue);
      setMessages((prev) => [...prev, { role: "assistant", content: answer }]);
    } catch (err) {
      setMessages((prev) => [...prev, { role: "assistant", content: `Sorry, I couldn't get an answer: ${err.message}` }]);
    } finally {
      setIsLoading(false);
    }
  };

  const handleKeyDown = (e) => {
    if (e.detail.key === "Enter" && !e.detail.shiftKey) handleSend();
  };

  return (
    <SpaceBetween size="s">
      <div style={{ display: "flex", flexDirection: "column", gap: "10px", minHeight: "260px", maxHeight: "400px", overflowY: "auto", padding: "8px", border: "1px solid #d1d5db", borderRadius: "8px", background: "#fff" }}>
        {messages.map((msg, i) => <Message key={i} msg={msg} />)}
        {isLoading && <Box padding="s"><Spinner /> <span style={{ fontSize: "13px", color: "#666" }}>Querying live analysis database...</span></Box>}
        <div ref={bottomRef} />
      </div>

      <FormField>
        <div style={{ display: "flex", gap: "8px", alignItems: "flex-end" }}>
          <div style={{ flex: 1 }}>
            <Input
              value={input}
              onChange={({ detail }) => setInput(detail.value)}
              onKeyDown={handleKeyDown}
              placeholder="Ask about topics, people, sentiment, timestamps..."
              disabled={isLoading}
            />
          </div>
          <Button variant="primary" onClick={handleSend} loading={isLoading} disabled={!input.trim()} iconName="send">
            Send
          </Button>
        </div>
      </FormField>

      <Box fontSize="body-s" color="text-body-secondary">
        Powered by live analysis database — answers are grounded in real segment inferences.
      </Box>
    </SpaceBetween>
  );
};

export default FlowChatPanel;
