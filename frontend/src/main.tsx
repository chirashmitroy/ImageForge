import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import { EventsProvider } from "./hooks/events";
import { ProjectsProvider } from "./hooks/projects";
import { UiProvider } from "./hooks/ui";
import "./styles/app.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter>
      <UiProvider>
        <EventsProvider>
          <ProjectsProvider>
            <App />
          </ProjectsProvider>
        </EventsProvider>
      </UiProvider>
    </BrowserRouter>
  </React.StrictMode>,
);
