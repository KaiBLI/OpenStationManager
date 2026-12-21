// SPDX-License-Identifier: GPL-3.0-or-later
import { useEffect, useState } from "react";
import { api, Block, GridCell, TopOfHour } from "../api";
import { MediaPicker, Modal, TypeBadge } from "../components";
import { fmtDur, useLoad, WEEKDAYS } from "../util";

/** Station-wide file played exactly at hh:00:00 every hour. */
function TopOfHourCard() {
  const [toh, setToh] = useState<TopOfHour | null>(null);
  const [picking, setPicking] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    api.topOfHour().then(setToh).catch((e) => setErr(String((e as Error).message)));
  }, []);

  const save = async (v: { enabled: boolean; media_id: number | null }) => {
    try {
      setToh(await api.putTopOfHour(v));
      setErr("");
    } catch (e) {
      setErr(String((e as Error).message));
    }
  };

  if (!toh) return null;
  const m = toh.media;
  return (
    <div className="card">
      <div className="row gap wrap">
        <h3 className="grow">Top of hour</h3>
        <label className="row gap">
          <input type="checkbox" checked={toh.enabled} disabled={!toh.media_id}
                 onChange={(e) => save({ enabled: e.target.checked, media_id: toh.media_id })} />
          Play every hour
        </label>
      </div>
      <p className="muted">
        Starts exactly at hh:00:00, fading out whatever is on air; the hour's log continues after it.
      </p>
      <div className="row gap wrap">
        {m ? (
          <>
            <TypeBadge type={m.kind} />
            <span className="grow">
              <span className="t-title">{m.title}</span> <span className="t-artist">{m.artist}</span>
              <span className="mono muted"> {fmtDur(m.duration)}</span>
              {!m.available && <span className="warn-text"> (file missing or disabled)</span>}
            </span>
          </>
        ) : (
          <span className="grow muted">No file chosen.</span>
        )}
        <button className="btn" onClick={() => setPicking(true)}>{m ? "Change file" : "Choose file"}</button>
        {m && <button className="btn ghost" onClick={() => save({ enabled: false, media_id: null })}>Clear</button>}
      </div>
      {toh.enabled && <p className="muted mono">Next: {new Date(toh.next_top).toLocaleTimeString()}</p>}
      {err && <div className="notice">{err}</div>}
      {picking && (
        <Modal title="Top-of-hour file" onClose={() => setPicking(false)}>
          <MediaPicker kind="jingle" onPick={(x) => { setPicking(false); save({ enabled: true, media_id: x.id }); }} />
        </Modal>
      )}
    </div>
  );
}

const key = (d: number, h: number) => `${d}:${h}`;
const WEEK = 7 * 24 * 60;

/** Blocks covering any part of each hour of the week. */
function blockCover(blocks: Block[]): Map<string, { block: Block; full: boolean }> {
  const out = new Map<string, { block: Block; full: boolean }>();
  for (const b of blocks) {
    for (const s of b.slots) {
      const a = s.weekday * 1440 + s.start_min;
      for (let m = Math.floor(a / 60) * 60; m < a + s.duration_min; m += 60) {
        const wm = m % WEEK;
        const full = m >= a && m + 60 <= a + s.duration_min;
        const k = key(Math.floor(wm / 1440), Math.floor((wm % 1440) / 60));
        if (!out.has(k) || full) out.set(k, { block: b, full });
      }
    }
  }
  return out;
}

export default function Grid() {
  const [clocks] = useLoad(api.clocks, []);
  const [grid, reload] = useLoad(api.grid, []);
  const [blocks] = useLoad(api.blocks, []);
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
  const cover = blockCover(blocks ?? []);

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
      <TopOfHourCard />
      <p className="muted">Blocks (set on the Blocks page) override the clock for the time they cover.</p>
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
                const blk = cover.get(key(d, h));
                const clockTitle = c?.name ?? "Unassigned (falls back to the first clock)";
                const style = {
                  background: blk?.full ? blk.block.color : c ? c.color : undefined,
                  ["--block-color" as string]: blk?.block.color,
                };
                return (
                  <div key={d} className={`grid-cell ${blk ? "has-block" : ""}`} style={style}
                       title={blk ? `Block: ${blk.block.name}${blk.full ? "" : ` (part of the hour; clock: ${clockTitle})`}` : clockTitle}
                       onMouseDown={() => { setPainting(true); paint(d, h); }}
                       onMouseEnter={() => painting && paint(d, h)}>
                    {blk && <span className="block-name">▤ {blk.block.name}</span>}
                    {!blk?.full && c?.name}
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
