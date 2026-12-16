// SPDX-License-Identifier: GPL-3.0-or-later
import { useRef, useState } from "react";
import { api, BulletinKind } from "../api";
import { fmtDur, useLoad } from "../util";

function Panel({ kind, data, onUploaded }: { kind: "news" | "traffic"; data: BulletinKind; onUploaded: () => void }) {
  const ref = useRef<HTMLInputElement>(null);
  const [msg, setMsg] = useState("");
  const upload = async (files: FileList | null) => {
    if (!files?.[0]) return;
    try {
      const r = await api.uploadBulletin(kind, files[0]);
      setMsg(`Stored as ${r.file}`);
      onUploaded();
    } catch (e) {
      setMsg(String((e as Error).message));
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
      setMsg(String((e as Error).message));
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
          <div className="card">
            <h3>Automatic sources</h3>
            {data.sources.length ? (
              <table className="table">
                <thead><tr><th>Kind</th><th>URL</th><th>Every</th><th>Last result</th></tr></thead>
                <tbody>
                  {data.sources.map((s) => (
                    <tr key={s.url}><td>{s.kind}</td><td className="mono">{s.url}</td><td>{s.interval_s}s</td><td>{s.last}</td></tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="muted">
                No URL sources configured. Add <code>[[bulletins.sources]]</code> entries to <code>osm.toml</code>, or have
                your newsroom drop files straight into the folders above (SFTP, Samba, rsync…).
              </p>
            )}
          </div>
        </>
      )}
    </div>
  );
}
