// SPDX-License-Identifier: GPL-3.0-or-later
import { useEffect, useState } from "react";
import { api } from "./api";
import { useLoad, useNow } from "./util";
import OnAir from "./pages/OnAir";
import LogPage from "./pages/Log";
import Library from "./pages/Library";
import Clocks from "./pages/Clocks";
import Grid from "./pages/Grid";
import Blocks from "./pages/Blocks";
import BulletinsPage from "./pages/Bulletins";
import Metadata from "./pages/Metadata";

const PAGES = [
  { id: "onair", label: "On Air", icon: "●", el: OnAir },
  { id: "log", label: "Log", icon: "☰", el: LogPage },
  { id: "library", label: "Library", icon: "♫", el: Library },
  { id: "clocks", label: "Clocks", icon: "◷", el: Clocks },
  { id: "blocks", label: "Blocks", icon: "▤", el: Blocks },
  { id: "grid", label: "Grid", icon: "▦", el: Grid },
  { id: "bulletins", label: "Bulletins", icon: "✎", el: BulletinsPage },
  { id: "metadata", label: "PAD Metadata", icon: "⌁", el: Metadata },
] as const;

type PageId = (typeof PAGES)[number]["id"];

function currentPage(): PageId {
  const h = location.hash.replace("#/", "");
  return (PAGES.find((p) => p.id === h)?.id ?? "onair") as PageId;
}

export default function App() {
  const [page, setPage] = useState<PageId>(currentPage);
  const [status] = useLoad(api.status, [], 5000);
  const now = useNow();

  useEffect(() => {
    const onHash = () => setPage(currentPage());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const Page = PAGES.find((p) => p.id === page)!.el;
  const onAir = !!status?.liquidsoap && !!status?.source_connected;

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">OSM</span>
          <div>
            <div className="brand-name">{status?.station ?? "OpenStationManager"}</div>
            <div className="brand-sub">Station automation</div>
          </div>
        </div>
        <nav>
          {PAGES.map((p) => (
            <a key={p.id} href={`#/${p.id}`} className={p.id === page ? "active" : ""}>
              <span className="nav-icon">{p.icon}</span>
              {p.label}
            </a>
          ))}
        </nav>
        <div className="sidebar-foot">
          <div>v{status?.version ?? "–"} · GPLv3</div>
        </div>
      </aside>
      <main>
        <header className="topbar">
          <div className={`onair-lamp ${onAir ? "live" : ""}`}>{onAir ? "ON AIR" : "OFF AIR"}</div>
          <div className="pills">
            <span className={`pill ${status?.liquidsoap ? "ok" : "bad"}`}>Playout</span>
            <span className={`pill ${status?.source_connected ? "ok" : "bad"}`}>Encoder</span>
            <span className="pill neutral">{status?.listeners ?? 0} listeners</span>
            {status?.last_error && <span className="pill bad" title={status.last_error}>Error</span>}
          </div>
          <div className="clock">{now.toLocaleTimeString([], { hour12: false })}</div>
        </header>
        <section className="content">
          <Page />
        </section>
      </main>
    </div>
  );
}
