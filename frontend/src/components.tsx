// SPDX-License-Identifier: GPL-3.0-or-later
import { ReactNode, useEffect, useState } from "react";
import { api, Media } from "./api";
import { fmtDur, TYPE_COLORS } from "./util";

export function TypeBadge({ type }: { type: string }) {
  return (
    <span className="badge" style={{ background: TYPE_COLORS[type] ?? TYPE_COLORS.other }}>
      {type}
    </span>
  );
}

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <h3>{title}</h3>
          <button className="btn ghost" onClick={onClose}>✕</button>
        </div>
        {children}
      </div>
    </div>
  );
}

/** Search the library and pick one item. */
export function MediaPicker({ onPick, kind = "" }: { onPick: (m: Media) => void; kind?: string }) {
  const [q, setQ] = useState("");
  const [k, setK] = useState(kind);
  const [items, setItems] = useState<Media[]>([]);
  useEffect(() => {
    const t = setTimeout(() => {
      api.media({ q, kind: k, limit: 50 }).then((r) => setItems(r.items)).catch(() => setItems([]));
    }, 200);
    return () => clearTimeout(t);
  }, [q, k]);
  return (
    <div>
      <div className="row gap">
        <input autoFocus placeholder="Search title, artist, album…" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={k} onChange={(e) => setK(e.target.value)}>
          <option value="">All kinds</option>
          {["song", "jingle", "sting", "advert", "programme", "other"].map((x) => <option key={x}>{x}</option>)}
        </select>
      </div>
      <div className="picker-list">
        {items.map((m) => (
          <button key={m.id} className="picker-item" onClick={() => onPick(m)}>
            <TypeBadge type={m.kind} />
            <span className="grow">
              <span className="t-title">{m.title}</span> <span className="t-artist">{m.artist}</span>
            </span>
            <span className="mono muted">{fmtDur(m.duration)}</span>
          </button>
        ))}
        {!items.length && <div className="muted pad">No matches.</div>}
      </div>
    </div>
  );
}
