// SPDX-License-Identifier: GPL-3.0-or-later
import { useEffect, useState } from "react";
import { api, Block, BlockItem, BlockSlot, Category, FillerPool, SlotType } from "../api";
import { MediaPicker, Modal, TypeBadge } from "../components";
import { useLoad, WEEKDAYS } from "../util";

const FILLER_KINDS = ["song", "jingle", "sting", "advert", "programme", "other"];
const ITEM_TYPES: SlotType[] = ["series", "show", "song", "jingle", "sting", "file", "news", "traffic", "advert"];
const KIND_FOR: Partial<Record<SlotType, string[]>> = {
  series: ["programme"], song: ["song"], jingle: ["jingle"], sting: ["sting", "jingle"], advert: ["advert"],
};

const hhmm = (min: number) => `${String(Math.floor(min / 60) % 24).padStart(2, "0")}:${String(min % 60).padStart(2, "0")}`;
const fromHhmm = (v: string) => {
  const [h, m] = v.split(":").map(Number);
  return (h || 0) * 60 + (m || 0);
};

/** Edit a list of filler pools (library kind + optional category). */
function FillerEditor({ pools, cats, onChange }: { pools: FillerPool[]; cats: Category[]; onChange: (p: FillerPool[]) => void }) {
  return (
    <div>
      {pools.map((p, i) => (
        <div key={i} className="row gap pad-b">
          <select value={p.kind} onChange={(e) => onChange(pools.map((x, j) => (j === i ? { kind: e.target.value, category: "" } : x)))}>
            {FILLER_KINDS.map((k) => <option key={k}>{k}</option>)}
          </select>
          <select value={p.category} onChange={(e) => onChange(pools.map((x, j) => (j === i ? { ...x, category: e.target.value } : x)))}>
            <option value="">(any category)</option>
            {cats.filter((c) => c.kind === p.kind && c.category).map((c) => <option key={c.category}>{c.category}</option>)}
          </select>
          <button className="btn ghost sm danger" onClick={() => onChange(pools.filter((_, j) => j !== i))}>✕</button>
        </div>
      ))}
      <button className="btn sm" onClick={() => onChange([...pools, { kind: "jingle", category: "" }])}>+ filler source</button>
    </div>
  );
}

function StationFiller({ cats }: { cats: Category[] }) {
  const [pools, setPools] = useState<FillerPool[] | null>(null);
  const [info, setInfo] = useState({ fallback: "", gap: 30 });
  const [msg, setMsg] = useState("");
  useEffect(() => {
    api.filler().then((f) => { setPools(f.pools); setInfo({ fallback: f.fallback_song_category, gap: f.min_gap_s }); });
  }, []);
  if (!pools) return null;
  const save = async () => {
    try {
      setPools((await api.putFiller(pools)).pools);
      setMsg("Saved. Applies to hours not yet generated.");
    } catch (e) {
      setMsg(String((e as Error).message));
    }
  };
  return (
    <div className="card">
      <h3>Station filler</h3>
      <p className="muted">
        Covers gaps before fixed-time programmes and at the end of blocks and hours, e.g. trails, interludes or short
        music. Only items that fit the gap are used; gaps under {info.gap}s are left. On air, filler is dropped if it
        would make a programme late. With no sources set, songs{info.fallback ? ` from "${info.fallback}"` : ""} are used.
      </p>
      <FillerEditor pools={pools} cats={cats} onChange={setPools} />
      <div className="row gap spread">
        <span className="muted">{msg}</span>
        <button className="btn primary" onClick={save}>Save filler</button>
      </div>
    </div>
  );
}

function ItemRow({ item, idx, cats, onChange, onMove, onRemove }: {
  item: BlockItem; idx: number; cats: Category[];
  onChange: (i: BlockItem) => void; onMove: (d: number) => void; onRemove: () => void;
}) {
  const [picking, setPicking] = useState(false);
  const kinds = KIND_FOR[item.slot_type];
  const options = kinds ? [...new Set(cats.filter((c) => kinds.includes(c.kind) && c.category).map((c) => c.category))] : [];
  return (
    <tr>
      <td className="mono muted">{idx + 1}</td>
      <td>
        <select value={item.slot_type} onChange={(e) => onChange({ ...item, slot_type: e.target.value as SlotType, category: "", media_id: null })}>
          {ITEM_TYPES.map((t) => <option key={t}>{t}</option>)}
        </select>
      </td>
      <td>
        {kinds && (
          <select value={item.category} onChange={(e) => onChange({ ...item, category: e.target.value })}>
            <option value="">{item.slot_type === "series" ? "(choose series)" : "(any)"}</option>
            {options.map((c) => <option key={c}>{c}</option>)}
          </select>
        )}
        {item.slot_type === "file" && (
          <button className="btn sm" onClick={() => setPicking(true)}>{item.media_id ? item.note || `Media #${item.media_id}` : "Choose…"}</button>
        )}
        {(item.slot_type === "news" || item.slot_type === "traffic") && <span className="muted">latest bulletin</span>}
        {item.slot_type === "show" && (
          <input value={item.category} placeholder="Show name, e.g. Dead Ringers"
                 title="Show name as it appears on the show plugin's site"
                 onChange={(e) => onChange({ ...item, category: e.target.value })} />
        )}
        {picking && (
          <Modal title="Choose a file" onClose={() => setPicking(false)}>
            <MediaPicker onPick={(m) => { onChange({ ...item, media_id: m.id, note: item.note || m.title }); setPicking(false); }} />
          </Modal>
        )}
      </td>
      <td>
        <input className="narrow mono" type="number" min={0} placeholder="follows"
               title="Fixed start, minutes after the block starts (blank = follows the previous item)"
               value={item.start_min ?? ""}
               onChange={(e) => onChange({ ...item, start_min: e.target.value === "" ? null : Number(e.target.value) })} />
      </td>
      <td><input value={item.note} onChange={(e) => onChange({ ...item, note: e.target.value })} /></td>
      <td className="right nowrap">
        <button className="btn ghost sm" onClick={() => onMove(-1)}>↑</button>
        <button className="btn ghost sm" onClick={() => onMove(1)}>↓</button>
        <button className="btn ghost sm danger" onClick={onRemove}>✕</button>
      </td>
    </tr>
  );
}

function SlotEditor({ slots, onChange }: { slots: BlockSlot[]; onChange: (s: BlockSlot[]) => void }) {
  const [days, setDays] = useState<number[]>([0, 1, 2, 3, 4]);
  const [start, setStart] = useState("18:00");
  const [end, setEnd] = useState("19:00");
  const add = () => {
    const s = fromHhmm(start);
    let len = fromHhmm(end) - s;
    if (len <= 0) len += 24 * 60; // runs past midnight
    onChange([...slots, ...days.map((d) => ({ weekday: d, start_min: s, duration_min: len }))]
      .sort((a, b) => a.weekday - b.weekday || a.start_min - b.start_min));
  };
  return (
    <div>
      <table className="table">
        <thead><tr><th>Day</th><th>Start</th><th>End</th><th>Length</th><th /></tr></thead>
        <tbody>
          {slots.map((s, i) => (
            <tr key={i}>
              <td>{WEEKDAYS[s.weekday]}</td>
              <td className="mono">{hhmm(s.start_min)}</td>
              <td className="mono">{hhmm(s.start_min + s.duration_min)}{s.start_min + s.duration_min > 1440 ? " +1d" : ""}</td>
              <td className="mono">{Math.floor(s.duration_min / 60)}h{String(s.duration_min % 60).padStart(2, "0")}</td>
              <td className="right"><button className="btn ghost sm danger" onClick={() => onChange(slots.filter((_, j) => j !== i))}>✕</button></td>
            </tr>
          ))}
          {!slots.length && <tr><td colSpan={5} className="muted">Not scheduled yet: add times below.</td></tr>}
        </tbody>
      </table>
      <div className="row gap wrap">
        {WEEKDAYS.map((d, i) => (
          <label key={d} className="row gap">
            <input type="checkbox" checked={days.includes(i)}
                   onChange={(e) => setDays(e.target.checked ? [...days, i].sort() : days.filter((x) => x !== i))} />
            {d}
          </label>
        ))}
        <input type="time" value={start} onChange={(e) => setStart(e.target.value)} />
        <span className="muted">to</span>
        <input type="time" value={end} onChange={(e) => setEnd(e.target.value)} />
        <button className="btn sm" onClick={add} disabled={!days.length}>+ Add times</button>
      </div>
    </div>
  );
}

export default function Blocks() {
  const [blocks, reload] = useLoad(api.blocks, []);
  const [cats] = useLoad(api.categories, []);
  const [selId, setSelId] = useState<number | null>(null);
  const [draft, setDraft] = useState<Block | null>(null);
  const [msg, setMsg] = useState("");

  useEffect(() => {
    if (!blocks) return;
    const b = blocks.find((x) => x.id === selId) ?? blocks[0] ?? null;
    setSelId(b?.id ?? null);
    setDraft(b ? structuredClone(b) : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [blocks, selId]);

  const create = async () => {
    try {
      const b = await api.createBlock({ name: "New block", color: "#22c55e", fill_with_repeat: false, filler: [], items: [], slots: [] });
      setSelId(b.id);
      reload();
    } catch (e) {
      setMsg(String((e as Error).message));
    }
  };

  const save = async () => {
    if (!draft) return;
    try {
      await api.updateBlock(draft);
      setMsg("Saved. Hours already generated keep their log; regenerate them in the Log view to apply.");
      reload();
    } catch (e) {
      setMsg(String((e as Error).message));
    }
  };

  const remove = async () => {
    if (!draft || !confirm(`Delete block "${draft.name}"? Its times go back to the hourly clocks.`)) return;
    await api.deleteBlock(draft.id);
    setSelId(null);
    reload();
  };

  const items = draft?.items ?? [];
  const setItems = (next: BlockItem[]) => draft && setDraft({ ...draft, items: next });

  return (
    <div>
      <div className="page-head">
        <h2>Programme blocks</h2>
        <button className="btn primary" onClick={create}>+ New block</button>
      </div>
      {msg && <div className="notice">{msg}</div>}
      <StationFiller cats={cats ?? []} />
      <div className="lib-layout">
        <div className="card cat-list">
          <h4>Blocks</h4>
          {(blocks ?? []).map((b) => (
            <button key={b.id} className={b.id === selId ? "active" : ""} onClick={() => setSelId(b.id)}>
              <span className="swatch" style={{ background: b.color }} /> {b.name}
            </button>
          ))}
          {!blocks?.length && <div className="muted pad">No blocks yet.</div>}
        </div>
        {draft && (
          <div className="card grow">
            <div className="form-grid">
              <label>Name<input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></label>
              <label>Colour<input type="color" value={draft.color} onChange={(e) => setDraft({ ...draft, color: e.target.value })} /></label>
              <label className="check">
                <input type="checkbox" checked={draft.fill_with_repeat} onChange={(e) => setDraft({ ...draft, fill_with_repeat: e.target.checked })} />
                Repeat series/song/jingle items to fill the block (e.g. a run of episodes)
              </label>
            </div>

            <h4>When it runs</h4>
            <SlotEditor slots={draft.slots} onChange={(slots) => setDraft({ ...draft, slots })} />

            <h4>Running order</h4>
            <p className="muted">
              Items play in order. Give an item a fixed start (minutes into the block, e.g. 30) to pin it; filler
              covers any gap before it and at the end of the block. Series items play the next episode each time.
            </p>
            <table className="table">
              <thead><tr><th>#</th><th>Type</th><th>Series / category / file</th><th>Starts at +min</th><th>Note</th><th /></tr></thead>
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
                {!items.length && <tr><td colSpan={6} className="muted">Empty: add programmes or songs below.</td></tr>}
              </tbody>
            </table>
            <div className="row gap wrap pad-b">
              {ITEM_TYPES.map((t) => (
                <button key={t} className="btn sm" onClick={() => setItems([...items, { slot_type: t, category: "", media_id: null, start_min: null, note: "" }])}>
                  + <TypeBadge type={t} />
                </button>
              ))}
            </div>

            <h4>Filler for this block</h4>
            <label className="check pad-b">
              <input type="checkbox" checked={draft.filler.length > 0}
                     onChange={(e) => setDraft({ ...draft, filler: e.target.checked ? [{ kind: "jingle", category: "" }] : [] })} />
              Use its own filler instead of the station filler
            </label>
            {draft.filler.length > 0 && (
              <FillerEditor pools={draft.filler} cats={cats ?? []} onChange={(filler) => setDraft({ ...draft, filler })} />
            )}

            <div className="row gap spread">
              <span />
              <div className="row gap">
                <button className="btn danger" onClick={remove}>Delete</button>
                <button className="btn primary" onClick={save}>Save block</button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
