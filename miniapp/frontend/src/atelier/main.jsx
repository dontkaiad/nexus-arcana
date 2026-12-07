import React from "react";
import ReactDOM from "react-dom/client";
import ErrorBoundary from "../components/ErrorBoundary.jsx";
import App from "./App.jsx";
import "./atelier.css";

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <ErrorBoundary label="atelier">
      <App />
    </ErrorBoundary>
  </React.StrictMode>,
);
