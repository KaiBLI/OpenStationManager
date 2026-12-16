// SPDX-License-Identifier: GPL-3.0-or-later
import { api } from "../api";
import { useLoad, useNowPlaying } from "../util";

export default function Metadata() {
  const np = useNowPlaying();
  const [md] = useLoad(api.metadata, [np?.now?.entry_id, np?.next?.[0]?.entry_id], 5000);
  const [status] = useLoad(api.status, []);
  return (
    <div>
      <div className="page-head">
        <h2>PAD metadata</h2>
      </div>
      <div className="card">
        <h3>Stream for the PAD service</h3>
        <p>
          Point ODCC (or any ICY-aware PAD encoder) at <code className="mono">{status?.stream_url}</code>, requesting
          in-stream metadata (<code>Icy-MetaData: 1</code>). A block is inserted every <b>{md?.metaint}</b> bytes.
        </p>
        <pre className="icy">{md?.icy}</pre>
      </div>
      <div className="grid-2">
        <div className="card">
          <h3>Fields</h3>
          <table className="table">
            <tbody>
              {Object.entries(md?.fields ?? {}).map(([k, v]) => (
                <tr key={k}><td className="mono">{k}</td><td className="mono break">{v || <span className="muted">(empty)</span>}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <div className="card">
          <h3>track_info (decoded)</h3>
          <table className="table">
            <thead><tr><th>status</th><th>@ (start)</th><th>type</th><th>id</th></tr></thead>
            <tbody>
              {(md?.track_info ?? []).map((t, i) => (
                <tr key={i}>
                  <td className="mono">{t.status}</td>
                  <td className="mono">{t["@"]} <span className="muted">{new Date(t["@"] * 1000).toLocaleTimeString([], { hour12: false })}</span></td>
                  <td className="mono">{t.type}</td>
                  <td className="mono">{t.id}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">
            H = on air, C = coming. Only music items are listed; while a jingle, link or bulletin airs the H entry is
            omitted and StreamTitle is blank, matching the reference stream.
          </p>
        </div>
      </div>
      <div className="card">
        <h3>Configuration (osm.toml → [metadata])</h3>
        <pre className="icy">{JSON.stringify(md?.config ?? {}, null, 2)}</pre>
      </div>
    </div>
  );
}
