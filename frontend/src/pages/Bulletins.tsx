// SPDX-License-Identifier: GPL-3.0-or-later
import { useEffect, useRef, useState } from "react";
import { api, BulletinBed, BulletinBedIn, BulletinKind, BulletinSource } from "../api";
import { MediaPicker, Modal, TypeBadge } from "../components";
import { fmtDur, useLoad } from "../util";

type Kind = "news" | "traffic";

const errText = (e: unknown) => String((e as Error).message);

/** Music bed mixed under this kind's bulletins, with a lead-in. */
function BedSettings({ kind }: { kind: Kind }) {
  const [bed, setBed] = useState<BulletinBed | null>(null);
  const [draft, setDraft] = useState<BulletinBedIn | null>(null);
  const [picking, setPicking] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    const load = () =>
      api.bulletinBed(kind).then((b) => { setBed(b); setDraft((d) => d ?? b); }).catch((e) => setErr(errText(e)));
    load();
    const t = setInterval(load, 10000); // the mix status changes in the background
    return () => clearInterval(t);
  }, [kind]);

  const save = async (v: BulletinBedIn) => {
    try {
      const b = await api.putBulletinBed(kind, v);
      setBed(b);
      setDraft(b);
      setErr("");
    } catch (e) {
      setErr(errText(e));
    }
  };

  if (!bed || !draft) return null;
  const m = bed.media;
  const num = (k: "lead_in_s" | "level_pct" | "tail_s", v: string) => setDraft({ ...draft, [k]: Number(v) });
  const changed =
    draft.lead_in_s !== bed.lead_in_s || draft.level_pct !== bed.level_pct || draft.tail_s !== bed.tail_s;
  const current: BulletinBedIn = {
    enabled: bed.enabled,
    media_id: bed.media_id,
    lead_in_s: bed.lead_in_s,
    level_pct: bed.level_pct,
    tail_s: bed.tail_s,
  };

  return (
    <div className="pad">
      <div className="row gap wrap">
        <h4 className="grow">Music bed</h4>
        <label className="row gap">
          <input type="checkbox" checked={bed.enabled} disabled={!bed.media_id}
                 onChange={(e) => save({ ...current, enabled: e.target.checked })} />
          Play under {kind} bulletins
        </label>
      </div>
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
          <span className="grow muted">No bed chosen.</span>
        )}
        <button className="btn" onClick={() => setPicking(true)}>{m ? "Change bed" : "Choose bed"}</button>
        {m && <button className="btn ghost" onClick={() => save({ ...current, enabled: false, media_id: null })}>Clear</button>}
      </div>
      <div className="form-grid pad">
        <label>Lead-in: bed alone before the voice (s)
          <input type="number" min={0} max={60} step={0.5} value={draft.lead_in_s} onChange={(e) => num("lead_in_s", e.target.value)} />
        </label>
        <label>Bed level under the voice (%)
          <input type="number" min={0} max={100} step={5} value={draft.level_pct} onChange={(e) => num("level_pct", e.target.value)} />
        </label>
        <label>Tail: bed after the voice, fading out (s)
          <input type="number" min={0} max={60} step={0.5} value={draft.tail_s} onChange={(e) => num("tail_s", e.target.value)} />
        </label>
        <div className="row gap">
          <button className="btn primary" disabled={!changed}
                  onClick={() => save({ ...current, lead_in_s: draft.lead_in_s, level_pct: draft.level_pct, tail_s: draft.tail_s })}>
            Save timings
          </button>
          {changed && <button className="btn ghost" onClick={() => setDraft(bed)}>Undo</button>}
        </div>
      </div>
      <p className="muted small">
        The bed plays at full level for the lead-in, dips as the voice starts, and fades out over the tail; a short bed
        loops. Each new bulletin is mixed in the background a few seconds after it arrives. Until then, or if mixing
        fails, the bulletin airs without the bed.
      </p>
      {bed.enabled && (
        <div className={`notice ${bed.status.startsWith("ready") ? "" : "warn-text"}`}>Bed: {bed.status}</div>
      )}
      {bed.enabled && !bed.ffmpeg && (
        <div className="notice warn-text">ffmpeg is not installed on this machine: <code>sudo apt install ffmpeg</code></div>
      )}
      {err && <div className="notice">{err}</div>}
      {picking && (
        <Modal title={`${kind === "news" ? "News" : "Traffic"} bed`} onClose={() => setPicking(false)}>
          <MediaPicker kind="jingle" onPick={(x) => { setPicking(false); save({ ...current, enabled: true, media_id: x.id }); }} />
        </Modal>
      )}
    </div>
  );
}

function Panel({ kind, data, onUploaded }: { kind: Kind; data: BulletinKind; onUploaded: () => void }) {
  const ref = useRef<HTMLInputElement>(null);
  const [msg, setMsg] = useState("");
  const upload = async (files: FileList | null) => {
    if (!files?.[0]) return;
    try {
      const r = await api.uploadBulletin(kind, files[0]);
      setMsg(`Stored as ${r.file}`);
      onUploaded();
    } catch (e) {
      setMsg(errText(e));
    }
  };
  const cur = data.current;
  return (
    <div className="card">
      <div className="row spread">
        <h3>{kind === "news" ? "News" : "Traffic & travel"}</h3>
        <button className="btn primary" onClick={() => ref.current?.click()}>Upload bulletin…</button>
        <input ref={ref} type="file" accept="audio/*" hidden onChange={(e) => upload(e.target.files)} />
      </div>
      <div className={`bulletin-status ${cur ? "ok" : "bad"}`}>
        {cur ? (
          <>
            <div className="big">{cur.file}</div>
            <div>{fmtDur(cur.duration)} long · recorded {fmtDur(cur.age_s)} ago · will air at the next {kind} slot</div>
          </>
        ) : (
          <div>No bulletin newer than {data.max_age_min} min. {kind} slots will be skipped.</div>
        )}
      </div>
      {msg && <div className="notice">{msg}</div>}
      <BedSettings kind={kind} />
      <div className="muted small mono">Drop folder: {data.folder}</div>
      <table className="table">
        <thead><tr><th>File</th><th>Modified</th><th className="right">Age</th></tr></thead>
        <tbody>
          {data.files.map((f) => (
            <tr key={f.file} className={f.age_s > data.max_age_min * 60 ? "dim" : ""}>
              <td className="mono">{f.file}</td>
              <td className="mono">{f.modified.replace("T", " ")}</td>
              <td className="mono right">{fmtDur(f.age_s)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** URLs polled for new bulletins: fixed ones from osm.toml, and ones entered here. */
function Sources({ sources, onSaved }: { sources: BulletinSource[]; onSaved: () => void }) {
  const [kind, setKind] = useState<Kind>("news");
  const [url, setUrl] = useState("");
  const [every, setEvery] = useState(60);
  const [err, setErr] = useState("");
  const web = sources.filter((s) => s.origin === "web");

  const put = async (next: BulletinSource[]) => {
    try {
      await api.putBulletinSources(next);
      setErr("");
      onSaved();
      return true;
    } catch (e) {
      setErr(errText(e));
      return false;
    }
  };
  const add = async () => {
    if (await put([...web, { kind, url: url.trim(), interval_s: every }])) setUrl("");
  };

  return (
    <div className="card">
      <h3>Bulletin sources</h3>
      <p className="muted">
        Web addresses of bulletin files, such as a provider's "latest bulletin" MP3. Each is checked on its interval;
        a file is only downloaded when it has changed, and the newest one airs at the next slot.
      </p>
      {sources.length > 0 && (
        <table className="table">
          <thead><tr><th>Kind</th><th>URL</th><th>Every</th><th>Last result</th><th></th></tr></thead>
          <tbody>
            {sources.map((s, i) => (
              <tr key={`${s.origin}-${s.kind}-${s.url}-${i}`}>
                <td>{s.kind}</td>
                <td className="mono">{s.url}</td>
                <td>{s.interval_s}s</td>
                <td>{s.last}</td>
                <td className="right">
                  {s.origin === "web" ? (
                    <button className="btn ghost" onClick={() => put(web.filter((w) => w !== s))}>Remove</button>
                  ) : (
                    <span className="muted small">osm.toml</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="row gap wrap pad">
        <select value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
          <option value="news">News</option>
          <option value="traffic">Traffic</option>
        </select>
        <input className="grow mono" placeholder="https://… latest bulletin .mp3" value={url} onChange={(e) => setUrl(e.target.value)} />
        <label className="row gap">
          every
          <input className="tiny" type="number" min={15} max={86400} value={every} onChange={(e) => setEvery(Number(e.target.value))} />
          s
        </label>
        <button className="btn primary" disabled={!url.trim()} onClick={add}>Add source</button>
      </div>
      {err && <div className="notice">{err}</div>}
      <p className="muted small">Files can also be dropped straight into the folders above (SFTP, Samba, rsync…).</p>
    </div>
  );
}

export default function BulletinsPage() {
  const [data, reload, error] = useLoad(api.bulletins, [], 10000);
  const [msg, setMsg] = useState("");
  const fetchNow = async () => {
    setMsg("Fetching…");
    try {
      const r = await api.fetchBulletins();
      setMsg(JSON.stringify(r));
      reload();
    } catch (e) {
      setMsg(errText(e));
    }
  };
  return (
    <div>
      <div className="page-head">
        <h2>Bulletins</h2>
        <button className="btn" onClick={fetchNow} disabled={!data?.sources.length}>Fetch from sources now</button>
      </div>
      {(error || msg) && <div className="notice">{error || msg}</div>}
      {data && (
        <>
          <div className="grid-2">
            <Panel kind="news" data={data.news} onUploaded={reload} />
            <Panel kind="traffic" data={data.traffic} onUploaded={reload} />
          </div>
          <Sources sources={data.sources} onSaved={reload} />
        </>
      )}
    </div>
  );
}
