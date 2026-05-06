import { Box, Container, Header, SpaceBetween } from "@cloudscape-design/components";

const Home = () => (
  <SpaceBetween size="l">
    <Container header={<Header variant="h1">TAMS Inference Client</Header>}>
      <Box>
        <p>
          Welcome to the TAMS Inference Client. Use the navigation to access:
        </p>
        <ul>
          <li><strong>ML Inference</strong> — View segment analysis, key moments, chapters, and chat with the AI agent for registered flows</li>
        </ul>
        <p>
          Flows are automatically registered when TAMS sends a <code>flows/created</code> event
          with a label containing "tams-inference".
        </p>
      </Box>
    </Container>
  </SpaceBetween>
);

export default Home;
