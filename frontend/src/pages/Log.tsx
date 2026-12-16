// SPDX-License-Identifier: GPL-3.0-or-later
import { useState } from "react";
import { api, LogEntry } from "../api";
import { MediaPicker, Modal, TypeBadge } from "../components";
import { fmtDur, fmtTime, isoHour, useLoad, useNowPlaying } from "../util";

export default function LogPage() {
  const [hour, setHour] = useState(() => isoHour(new Date()));
  const np = useNowPlaying();
  const [data, reload, error] = useLoad(() => api.log(hour), [hour, np?.now?.entry_id], 15000);
  const [insertAt, setInsertAt] = useState<number | null>(null);
  const [msg, setMsg] = useState("");

  const shift = (h: number) => {
    const d = new Date(hour);
    d.setHours(d.getHours() + h);
    setHour(isoHour(d));
  };

  const run = async (fn: () => Promise<unknown>) => {
    try {
      await fn();
      setMsg("");
      reload();
    } catch (e) {
      setMsg(String((e as Error).message));
    }
  };

  const entries = data?.entries ?? [];
  const move = (idx: number, delta: number) => {
    const ids = entries.map((e) => e.id);
    const j = idx + delta;
    if (j < 0 || j >= ids.length) return;
    [ids[idx], ids[j]] = [ids[j], ids[idx]];
    run(() => api.reorder(hour, ids));
  };
  const total = entries.filter((e) => e.status !== "skipped").reduce((a, e) => a + e.duration, 0);

  return (
    <div>
      <div className="page-head">
        <h2>Playout log</h2>
        <div className="row gap">
          <button className="btn" onClick={() => shift(-1)}>◀</button>
          <input type="datetime-local" step={3600} value={hour.slice(0, 16)}
                 onChange={(e) => e.target.value && setHour(isoHour(new Date(e.target.value)))} />
          <button className="btn" onClick={() => shift(1)}>▶</button>
          <button className="btn" onClick={() => setHour(isoHour(new Date()))}>Now</button>
          <button className="btn primary" onClick={() => run(() => api.generate(hour))}
                  title="Rebuild this hour from its clock (only if nothing has aired yet)">Regenerate hour</button>
        </div>
      </div>
      {(error || msg) && <div className="error">{error || msg}</div>}
      <div className="card">
        <div className="row spread">
          <span className="muted">{entries.length} items · {fmtDur(total)} planned</span>
          <button className="btn" onClick={() => setInsertAt(entries.length)}>+ Add item at end</button>
        </div>
        <table className="table log-table">
          <thead>
            <tr><th>Time</th><th>Type</th><th>Title / Artist</th><th>Category</th><th className="right">Dur</th><th>Status</th><th /></tr>
          </thead>
          <tbody>
            {entries.map((e: LogEntry, i) => (
              <tr key={e.id} className={`status-${e.status}`}>
                <td className="mono time">
                  {fmtTime(e.started_at ?? e.planned_start)}
                  {e.hard && <span className="tag" title="Hard-timed"> ⏱</span>}
                </td>
                <td><TypeBadge type={e.slot_type} /></td>
                <td>
                  <div className="t-title">{e.title || <span className="muted">(unresolved)</span>}</div>
                  <div className="t-artist">{e.artist}{e.note && <span className="muted"> · {e.note}</span>}</div>
                </td>
                <td className="muted">{e.category}</td>
                <td className="mono right">{fmtDur(e.duration)}</td>
                <td><span className={`status status-${e.status}`}>{e.status}</span></td>
                <td className="actions">
                  {e.status === "scheduled" && (
                    <>
                      <button className="btn ghost sm" onClick={() => move(i, -1)} title="Move up">↑</button>
                      <button className="btn ghost sm" onClick={() => move(i, 1)} title="Move down">↓</button>
                      <button className="btn ghost sm" onClick={() => setInsertAt(i)} title="Insert before">＋</button>
                      <button className="btn ghost sm danger" onClick={() => run(() => api.removeEntry(e.id))} title="Remove">✕</button>
                    </>
                  )}
                </td>
              </tr>
            ))}
            {!entries.length && (
              <tr><td colSpan={7} className="muted pad">No log for this hour. It is generated automatically shortly before air, or press Regenerate.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {insertAt !== null && (
        <Modal title="Insert into log" onClose={() => setInsertAt(null)}>
          <div className="row gap pad-b">
            <button className="btn" onClick={() => { const p = insertAt; setInsertAt(null); run(() => api.insert({ hour, position: p, slot_type: "news" })); }}>News bulletin</button>
            <button className="btn" onClick={() => { const p = insertAt; setInsertAt(null); run(() => api.insert({ hour, position: p, slot_type: "traffic" })); }}>Traffic bulletin</button>
          </div>
          <MediaPicker onPick={(m) => { const p = insertAt; setInsertAt(null); run(() => api.insert({ hour, position: p, slot_type: "file", media_id: m.id })); }} />
        </Modal>
      )}
    </div>
  );
}
