import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { listScenarios, type Scenario } from "./api";
import "./styles.css";

type CatalogState =
  | { status: "loading" }
  | { status: "ready"; scenarios: Scenario[] }
  | { status: "error" };

const dateFormat = new Intl.DateTimeFormat("ru-RU", {
  dateStyle: "long",
  timeZone: "UTC",
});

function App() {
  const [catalog, setCatalog] = useState<CatalogState>({ status: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    listScenarios(controller.signal)
      .then((scenarios) => setCatalog({ status: "ready", scenarios }))
      .catch(() => {
        if (!controller.signal.aborted) {
          setCatalog({ status: "error" });
        }
      });
    return () => controller.abort();
  }, []);

  return (
    <main>
      <header>
        <p>Северный завоз</p>
        <h1>ArcticFlow</h1>
      </header>
      <section aria-labelledby="scenario-heading">
        <h2 id="scenario-heading">Сценарии разработки</h2>
        {catalog.status === "loading" && <p role="status">Загружаем сценарии…</p>}
        {catalog.status === "error" && (
          <p role="alert">Каталог недоступен. Проверьте запуск backend и PostgreSQL.</p>
        )}
        {catalog.status === "ready" && (
          <ul>
            {catalog.scenarios.map((scenario) => (
              <li key={scenario.id}>
                <strong>{scenario.label}</strong>
                <span>
                  {scenario.origin_class === "synthetic" ? "Учебный сценарий" : "Исторический контекст"}
                  {" · "}
                  {scenario.reference_cutoffs
                    .map((cutoff) => dateFormat.format(new Date(cutoff)))
                    .join(", ")}{" "}
                  (UTC)
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
      <a href="/api/docs">Документация API</a>
    </main>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing React root");
createRoot(root).render(<App />);
