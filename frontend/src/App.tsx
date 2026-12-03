import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./layouts/Layout";
import Dashboard from "./pages/Dashboard";
import Extractor from "./pages/Extractor";
import Remover from "./pages/Remover";
import Videos from "./pages/Videos";
import Upscaler from "./pages/Upscaler";
import Library from "./pages/Library";
import Projects from "./pages/Projects";
import ProjectDetail from "./pages/ProjectDetail";
import Jobs from "./pages/Jobs";
import Settings from "./pages/Settings";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="extractor" element={<Extractor />} />
        <Route path="remover" element={<Remover />} />
        <Route path="videos" element={<Videos />} />
        <Route path="upscale" element={<Upscaler />} />
        <Route path="library" element={<Library />} />
        <Route path="projects" element={<Projects />} />
        <Route path="projects/:id" element={<ProjectDetail />} />
        <Route path="jobs" element={<Jobs />} />
        <Route path="settings" element={<Settings />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
