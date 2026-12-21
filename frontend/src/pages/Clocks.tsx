// SPDX-License-Identifier: GPL-3.0-or-later
import { useEffect, useMemo, useState } from "react";
import { api, Category, Clock, ClockItem, SLOT_TYPES, SlotType } from "../api";
import { MediaPicker, Modal, TypeBadge } from "../components";
import { TYPE_COLORS, useLoad } from "../util";

// Nominal lengths used only to draw the clock wheel.
const NOMINAL: Record<SlotType, number> = { song: 210, jingle: 8, sting: 5, advert: 30, series: 1740, news: 120, traffic: 60, file: 60, show: 1800 };

function ClockWheel({ items }: { items: ClockItem[] }) {
  const segs = useMemo(() => {
    const out: { start: number; len: number; type: SlotType }[] = [];
    let t = 0;
    for (const it of items) {
      if (it.hard_minute !== null && it.hard_minute !== undefined) t = Math.max(t, it.hard_minute * 60);
      const len = NOMINAL[it.slot_type];
      out.push({ start: t, len, type: it.slot_type });
      t += len;
    }
    return out;
  }, [items]);
  const R = 90, C = 100;
  const pt = (sec: number, r: number) => {
    const a = (sec / 3600) * 2 * Math.PI - Math.PI / 2;
    return [C + r * Math.cos(a), C + r * Math.sin(a)];
  };
  return (
    <svg viewBox="0 0 200 200" className="wheel">
      <circle cx={C} cy={C} r={R} className="wheel-bg" />
      {segs.filter((s) => s.start < 3600).map((s, i) => {
        const end = Math.min(3600, s.start + s.len);
        const [x1, y1] = pt(s.start, R);
        const [x2, y2] = pt(end, R);
        const large = end - s.start > 1800 ? 1 : 0;
        return (
          <path key={i} d={`M${C},${C} L${x1},${y1} A${R},${R} 0 ${large} 1 ${x2},${y2} Z`}
                fill={TYPE_COLORS[s.type]} stroke="#0b1220" strokeWidth={0.6} />
        );
      })}
      <circle cx={C} cy={C} r={48} className="wheel-hole" />
      {[0, 15, 30, 45].map((m) => {
        const [x, y] = pt(m * 60, 60);
        return <text key={m} x={x} y={y + 3} textAnchor="middle" className="wheel-label">:{String(m).padStart(2, "0")}</text>;
      })}
    </svg>
  );
}

function ItemRow({ item, idx, cats, onChange, onMove, onRemove }: {
  item: ClockItem; idx: number; cats: Category[];
  onChange: (i: ClockItem) => void; onMove: (d: number) => void; onRemove: () => void;
}) {
  const [picking, setPicking] = useState(false);
  const kindForSlot = item.slot_type === "sting" ? ["sting", "jingle"] : item.slot_type === "series" ? ["programme"] : [item.slot_type];
  const options = cats.filter((c) => kindForSlot.includes(c.kind));
  const needsCategory = ["song", "jingle", "sting", "advert", "series"].includes(item.slot_type);
  return (
    <tr>
      <td className="mono muted">{idx + 1}</td>
      <td>
        <select value={item.slot_type} onChange={(e) => onChange({ ...item, slot_type: e.target.value as SlotType, category: "", media_id: null })}>
          {SLOT_TYPES.map((t) => <option key={t}>{t}</option>)}
        </select>
      </td>
      <td>
        {needsCategory && (
          <select value={item.category} onChange={(e) => onChange({ ...item, category: e.target.value })}>
            <option value="">{item.slot_type === "series" ? "(choose series)" : "(any)"}</option>
            {[...new Set(options.map((o) => o.category))].filter(Boolean).map((c) => <option key={c}>{c}</option>)}
          </select>
        )}
        {item.slot_type === "file" && (
          <button className="btn sm" onClick={() => setPicking(true)}>{item.media_id ? `Media #${item.media_id}` : "Choose…"}</button>
        )}
        {(item.slot_type === "news" || item.slot_type === "traffic") && <span className="muted">latest bulletin</span>}
        {item.slot_type === "show" && (
          <input value={item.category} placeholder="Show name, e.g. Dead Ringers"
                 title="Show name as it appears on the show plugin's site"
                 onChange={(e) => onChange({ ...item, category: e.target.value })} />
        )}
      </td>
      <td>
        <input className="tiny" type="number" min={0} max={59} placeholder="—"
               value={item.hard_minute ?? ""} title="Hard start minute past the hour (blank = soft)"
               onChange={(e) => onChange({ ...item, hard_minute: e.target.value === "" ? null : Number(e.target.value) })} />
      </td>
      <td><input value={item.note} placeholder="note" onChange={(e) => onChange({ ...item, note: e.target.value })} /></td>
      <td className="actions">
        <button className="btn ghost sm" onClick={() => onMove(-1)}>↑</button>
        <button className="btn ghost sm" onClick={() => onMove(1)}>↓</button>
        <button className="btn ghost sm danger" onClick={onRemove}>✕</button>
      </td>
      {picking && (
        <td>
          <Modal title="Choose fixed item" onClose={() => setPicking(false)}>
            <MediaPicker onPick={(m) => { onChange({ ...item, media_id: m.id, note: item.note || m.title }); setPicking(false); }} />
          </Modal>
        </td>
      )}
    </tr>
  );
}

export default function Clocks() {
  const [clocks, reload] = useLoad(api.clocks, []);
  const [cats] = useLoad(api.categories, []);
  const [selId, setSelId] = useState<number | null>(null);
  const [draft, setDraft] = useState<Clock | null>(null);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    if (!clocks) return;
    const c = clocks.find((x) => x.id === selId) ?? clocks[0] ?? null;
    setSelId(c?.id ?? null);
    setDraft(c ? structuredClone(c) : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [clocks, selId]);

  const create = async () => {
    const c = await api.createClock({ name: "New clock", color: "#22c55e", fill_with_repeat: true, items: [
      { slot_type: "jingle", category: "", media_id: null, hard_minute: 0, note: "Top of hour" },
      { slot_type: "news", category: "", media_id: null, hard_minute: null, note: "" },
      { slot_type: "song", category: "", media_id: null, hard_minute: null, note: "" },
    ] });
    setSelId(c.id);
    reload();
  };

  const save = async () => {
    if (!draft) return;
    try {
      await api.updateClock(draft);
      setMsg("Saved. Hours already generated keep their log; regenerate them in the Log view to apply.");
      reload();
    } catch (e) {
      setMsg(String((e as Error).message));
    }
  };

  const remove = async () => {
    if (!draft || !confirm(`Delete clock "${draft.name}"? Grid hours using it become unassigned.`)) return;
    await api.deleteClock(draft.id);
    setSelId(null);
    reload();
  };

  const setItems = (items: ClockItem[]) => draft && setDraft({ ...draft, items });
  const items = draft?.items ?? [];

  return (
    <div>
      <div className="page-head">
        <h2>Clocks</h2>
        <button className="btn primary" onClick={create}>+ New clock</button>
      </div>
      {msg && <div className="notice">{msg}</div>}
      <div className="lib-layout">
        <div className="card cat-list">
          <h4>Clocks</h4>
          {(clocks ?? []).map((c) => (
            <button key={c.id} className={c.id === selId ? "active" : ""} onClick={() => setSelId(c.id)}>
              <span className="swatch" style={{ background: c.color }} /> {c.name}
            </button>
          ))}
          {!clocks?.length && <div className="muted pad">No clocks yet.</div>}
        </div>
        {draft && (
          <div className="card grow">
            <div className="clock-head">
              <ClockWheel items={items} />
              <div className="form-grid">
                <label>Name<input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></label>
                <label>Colour<input type="color" value={draft.color} onChange={(e) => setDraft({ ...draft, color: e.target.value })} /></label>
                <label className="check">
                  <input type="checkbox" checked={draft.fill_with_repeat} onChange={(e) => setDraft({ ...draft, fill_with_repeat: e.target.checked })} />
                  Repeat song/jingle slots to fill the hour
                </label>
                <div className="legend">
                  {SLOT_TYPES.map((t) => <TypeBadge key={t} type={t} />)}
                </div>
              </div>
            </div>
            <table className="table">
              <thead><tr><th>#</th><th>Slot</th><th>Category / item</th><th>Hard :mm</th><th>Note</th><th /></tr></thead>
              <tbody>
                {items.map((it, i) => (
                  <ItemRow key={i} item={it} idx={i} cats={cats ?? []}
                    onChange={(n) => setItems(items.map((x, j) => (j === i ? n : x)))}
                    onMove={(d) => {
                      const j = i + d;
                      if (j < 0 || j >= items.length) return;
                      const copy = [...items];
                      [copy[i], copy[j]] = [copy[j], copy[i]];
                      setItems(copy);
                    }}
                    onRemove={() => setItems(items.filter((_, j) => j !== i))} />
                ))}
              </tbody>
            </table>
            <div className="row gap spread">
              <div className="row gap">
                {(["song", "jingle", "sting", "series", "show", "news", "traffic", "advert"] as SlotType[]).map((t) => (
                  <button key={t} className="btn sm" onClick={() => setItems([...items, { slot_type: t, category: "", media_id: null, hard_minute: null, note: "" }])}>
                    + {t}
                  </button>
                ))}
              </div>
              <div className="row gap">
                <button className="btn danger" onClick={remove}>Delete</button>
                <button className="btn primary" onClick={save}>Save clock</button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
