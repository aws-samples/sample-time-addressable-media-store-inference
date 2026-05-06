import { HashRouter, Route, Routes } from "react-router-dom";

import Layout from "@/views/Layout";
import Home from "@/views/Home";
import MLInference from "@/views/MLInference";
import Settings from "@/views/Settings";

const App = () => {
  return (
    <HashRouter>
      <Routes>
        <Route path="/" element={<Layout />}>
          <Route index element={<Home />} />
          <Route path="ml-inference" element={<MLInference />} />
          <Route path="settings" element={<Settings />} />
        </Route>
      </Routes>
    </HashRouter>
  );
};

export default App;
