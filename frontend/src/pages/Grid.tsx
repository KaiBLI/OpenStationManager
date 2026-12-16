// SPDX-License-Identifier: GPL-3.0-or-later
import { useEffect, useState } from "react";
import { api, GridCell } from "../api";
import { useLoad, WEEKDAYS } from "../util";

const key = (d: number, h: number) => `${d}:${h}`;

export default function Grid() {
  const [clocks] = useLoad(api.clocks, []);
  const [grid, reload] = useLoad(api.grid, []);
  const [cells, setCells] = useState<Map<string, number | null>>(new Map());
  const [brush, setBrush] = useState<number | null>(null);
  const [painting, setPainting] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    if (!grid) return;
    const m = new Map<string, number | null>();
    grid.forEach((g) => m.set(key(g.weekday, g.hour), g.clock_id));
    setCells(m);
    setDirty(false);
  }, [grid]);

  useEffect(() => {
    if (brush === null && clocks?.length) setBrush(clocks[0].id);
  }, [clocks, brush]);

  useEffect(() => {
    const up = () => setPainting(false);
    window.addEventListener("mouseup", up);
    return () => window.removeEventListener("mouseup", up);
  }, []);

  const paint = (d: number, h: number) => {
    const m = new Map(cells);
    m.set(key(d, h), brush);
    setCells(m);
    setDirty(true);
  };

  const fillAll = () => {
    const m = new Map<string, number | null>();
    for (let d = 0; d < 7; d++) for (let h = 0; h < 24; h++) m.set(key(d, h), brush);
    setCells(m);
    setDirty(true);
  };

  const save = async () => {
    const out: GridCell[] = [];
    for (let d = 0; d < 7; d++) for (let h = 0; h < 24; h++) out.push({ weekday: d, hour: h, clock_id: cells.get(key(d, h)) ?? null });
    try {
      await api.putGrid(out);
      setMsg("Grid saved. Applies to hours not yet generated.");
      reload();
    } catch (e) {
      setMsg(String((e as Error).message));
    }
  };

  const clockById = new Map((clocks ?? []).map((c) => [c.id, c]));

  return (
    <div>
      <div className="page-head">
        <h2>Weekly grid</h2>
        <div className="row gap">
          <button className="btn" onClick={fillAll}>Fill all with brush</button>
          <button className="btn primary" onClick={save} disabled={!dirty}>Save grid</button>
        </div>
      </div>
      {msg && <div className="notice">{msg}</div>}
      <div className="card">
        <div className="row gap wrap pad-b">
          <span className="muted">Brush:</span>
          {(clocks ?? []).map((c) => (
            <button key={c.id} className={`chip ${brush === c.id ? "active" : ""}`} onClick={() => setBrush(c.id)}>
              <span className="swatch" style={{ background: c.color }} /> {c.name}
            </button>
          ))}
          <button className={`chip ${brush === null ? "active" : ""}`} onClick={() => setBrush(null)}>Eraser</button>
        </div>
        <div className="grid-table" onMouseLeave={() => setPainting(false)}>
          <div className="grid-corner" />
          {WEEKDAYS.map((d) => <div key={d} className="grid-day">{d}</div>)}
          {Array.from({ length: 24 }, (_, h) => (
            <div key={h} className="grid-row">
              <div className="grid-hour mono">{String(h).padStart(2, "0")}:00</div>
              {WEEKDAYS.map((_, d) => {
                const c = clockById.get(cells.get(key(d, h)) ?? -1);
                return (
                  <div key={d} className="grid-cell"
                       style={{ background: c ? c.color : undefined }}
                       title={c?.name ?? "Unassigned (falls back to the first clock)"}
                       onMouseDown={() => { setPainting(true); paint(d, h); }}
                       onMouseEnter={() => painting && paint(d, h)}>
                    {c?.name}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
