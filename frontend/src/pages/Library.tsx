// SPDX-License-Identifier: GPL-3.0-or-later
import { useRef, useState } from "react";
import { api, Media, MEDIA_KINDS } from "../api";
import { Modal, TypeBadge } from "../components";
import { fmtDur, useLoad } from "../util";

const PAGE = 100;

function EditMedia({ media, onClose, onSaved }: { media: Media; onClose: () => void; onSaved: () => void }) {
  const [m, setM] = useState<Media>(media);
  const [err, setErr] = useState("");
  const set = (k: keyof Media, v: unknown) => setM({ ...m, [k]: v });
  const save = async () => {
    try {
      await api.patchMedia(m.id, {
        kind: m.kind, category: m.category, title: m.title, artist: m.artist, album: m.album,
        year: m.year, isrc: m.isrc, external_id: m.external_id, cue_in: Number(m.cue_in),
        cue_out: Number(m.cue_out), intro: Number(m.intro), enabled: m.enabled,
      });
      onSaved();
      onClose();
    } catch (e) {
      setErr(String((e as Error).message));
    }
  };
  return (
    <Modal title={`Edit · ${media.file}`} onClose={onClose}>
      <div className="edit-media">
        {m.has_art && <img className="art" src={`/art/${m.id}`} width={140} height={140} alt="" />}
        <div className="form-grid">
          <label>Title<input value={m.title} onChange={(e) => set("title", e.target.value)} /></label>
          <label>Artist<input value={m.artist} onChange={(e) => set("artist", e.target.value)} /></label>
          <label>Album<input value={m.album} onChange={(e) => set("album", e.target.value)} /></label>
          <label>Year<input value={m.year} onChange={(e) => set("year", e.target.value)} /></label>
          <label>Kind
            <select value={m.kind} onChange={(e) => set("kind", e.target.value)}>
              {MEDIA_KINDS.map((k) => <option key={k}>{k}</option>)}
            </select>
          </label>
          <label>Category<input value={m.category} onChange={(e) => set("category", e.target.value)} /></label>
          <label>ISRC<input value={m.isrc} onChange={(e) => set("isrc", e.target.value)} /></label>
          <label title="Identifier sent to the PAD service in track_info. Blank = internal id.">
            PAD track id<input value={m.external_id} placeholder={String(m.id)} onChange={(e) => set("external_id", e.target.value)} />
          </label>
          <label>Cue in (s)<input type="number" step="0.1" value={m.cue_in} onChange={(e) => set("cue_in", e.target.value)} /></label>
          <label>Cue out (s, 0 = end)<input type="number" step="0.1" value={m.cue_out} onChange={(e) => set("cue_out", e.target.value)} /></label>
          <label>Intro (s)<input type="number" step="0.1" value={m.intro} onChange={(e) => set("intro", e.target.value)} /></label>
          <label className="check"><input type="checkbox" checked={m.enabled} onChange={(e) => set("enabled", e.target.checked)} /> Enabled for scheduling</label>
        </div>
      </div>
      <div className="muted small mono">{m.path}</div>
      {err && <div className="error">{err}</div>}
      <div className="row gap end">
        <button className="btn" onClick={onClose}>Cancel</button>
        <button className="btn primary" onClick={save}>Save</button>
      </div>
    </Modal>
  );
}

export default function Library() {
  const [kind, setKind] = useState("song");
  const [category, setCategory] = useState<string | undefined>(undefined);
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [edit, setEdit] = useState<Media | null>(null);
  const [msg, setMsg] = useState("");
  const [uploadCat, setUploadCat] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const [cats, reloadCats] = useLoad(api.categories, []);
  const [data, reload] = useLoad(() => api.media({ kind, category, q, limit: PAGE, offset }), [kind, category, q, offset]);

  const scan = async () => {
    setMsg("Scanning…");
    try {
      const r = await api.scan();
      setMsg(`Scan complete: ${r.added} added, ${r.updated} updated, ${r.missing} missing, ${r.errors} errors.`);
      reload();
      reloadCats();
    } catch (e) {
      setMsg(String((e as Error).message));
    }
  };

  const upload = async (files: FileList | null) => {
    if (!files?.length) return;
    let ok = 0;
    for (const f of Array.from(files)) {
      setMsg(`Uploading ${f.name}…`);
      try {
        await api.upload(f, kind === "other" ? "song" : kind, uploadCat);
        ok++;
      } catch (e) {
        setMsg(`${f.name}: ${(e as Error).message}`);
      }
    }
    setMsg(`Uploaded ${ok} of ${files.length} file(s).`);
    reload();
    reloadCats();
  };

  const kindCats = (cats ?? []).filter((c) => c.kind === kind);

  return (
    <div>
      <div className="page-head">
        <h2>Library</h2>
        <div className="row gap">
          <button className="btn" onClick={scan}>Rescan folders</button>
          <input className="narrow" placeholder="Upload category" value={uploadCat} onChange={(e) => setUploadCat(e.target.value)} />
          <button className="btn primary" onClick={() => fileRef.current?.click()}>Upload {kind}s…</button>
          <input ref={fileRef} type="file" multiple accept="audio/*" hidden onChange={(e) => upload(e.target.files)} />
        </div>
      </div>
      {msg && <div className="notice">{msg}</div>}
      <div className="tabs">
        {MEDIA_KINDS.map((k) => (
          <button key={k} className={k === kind ? "active" : ""} onClick={() => { setKind(k); setCategory(undefined); setOffset(0); }}>
            {k}s
          </button>
        ))}
      </div>
      <div className="lib-layout">
        <div className="card cat-list">
          <h4>Categories</h4>
          <button className={category === undefined ? "active" : ""} onClick={() => { setCategory(undefined); setOffset(0); }}>All</button>
          {kindCats.map((c) => (
            <button key={c.category} className={category === c.category ? "active" : ""} onClick={() => { setCategory(c.category); setOffset(0); }}>
              {c.category || <em>uncategorised</em>} <span className="muted">{c.count}</span>
            </button>
          ))}
        </div>
        <div className="card grow">
          <div className="row spread">
            <input placeholder="Search…" value={q} onChange={(e) => { setQ(e.target.value); setOffset(0); }} />
            <span className="muted">{data?.total ?? 0} items</span>
          </div>
          <table className="table">
            <thead>
              <tr><th /><th>Title</th><th>Artist</th><th>Category</th><th className="right">Dur</th><th className="right">Plays</th><th>Last played</th></tr>
            </thead>
            <tbody>
              {(data?.items ?? []).map((m) => (
                <tr key={m.id} className={`clickable ${!m.enabled || m.missing ? "dim" : ""}`} onClick={() => setEdit(m)}>
                  <td>{m.has_art ? <img className="thumb" src={`/art/${m.id}`} alt="" /> : <TypeBadge type={m.kind} />}</td>
                  <td className="t-title">{m.title}{m.missing && <span className="tag bad"> missing</span>}</td>
                  <td>{m.artist}</td>
                  <td className="muted">{m.category}</td>
                  <td className="mono right">{fmtDur(m.duration)}</td>
                  <td className="mono right">{m.play_count}</td>
                  <td className="mono muted">{m.last_played?.replace("T", " ") ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="row gap end">
            <button className="btn" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Prev</button>
            <button className="btn" disabled={(data?.total ?? 0) <= offset + PAGE} onClick={() => setOffset(offset + PAGE)}>Next</button>
          </div>
        </div>
      </div>
      {edit && <EditMedia media={edit} onClose={() => setEdit(null)} onSaved={() => { reload(); reloadCats(); }} />}
    </div>
  );
}
