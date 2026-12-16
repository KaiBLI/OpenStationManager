// SPDX-License-Identifier: GPL-3.0-or-later
import { useState } from "react";
import { api, NowItem } from "../api";
import { TypeBadge } from "../components";
import { fmtDur, fmtTime, useLoad, useNow, useNowPlaying } from "../util";

function Artwork({ item, size = 220 }: { item: NowItem | null; size?: number }) {
  if (item?.artwork) {
    return <img className="art" src={item.artwork} width={size} height={size} alt="" />;
  }
  return (
    <div className="art art-empty" style={{ width: size, height: size }}>
      {item ? item.type.toUpperCase() : "—"}
    </div>
  );
}

export default function OnAir() {
  const np = useNowPlaying();
  const now = useNow(250);
  const [history, reloadHistory] = useLoad(() => api.history(15), [np?.now?.entry_id]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const cur = np?.now ?? null;

  const elapsed = cur ? Math.max(0, now.getTime() / 1000 - cur.start_unix) : 0;
  const remaining = cur ? Math.max(0, cur.duration - elapsed) : 0;
  const pct = cur && cur.duration ? Math.min(100, (elapsed / cur.duration) * 100) : 0;

  const skip = async () => {
    setBusy(true);
    try {
      await api.skip();
      setMsg("");
      setTimeout(reloadHistory, 1500);
    } catch (e) {
      setMsg(String((e as Error).message));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="onair">
      <div className="card now-card">
        <Artwork item={cur} />
        <div className="now-body">
          <div className="eyebrow">
            Now playing {cur && <TypeBadge type={cur.type} />} {cur?.category && <span className="muted">· {cur.category}</span>}
          </div>
          <h1 className="now-title">{cur?.title || (cur ? "—" : "Nothing on air")}</h1>
          <h2 className="now-artist">{cur?.artist}</h2>
          {cur?.album && <div className="muted">{cur.album}{cur.year && ` (${cur.year})`}</div>}
          <div className="progress">
            <div className="progress-bar" style={{ width: `${pct}%` }} />
          </div>
          <div className="progress-times">
            <span>{fmtDur(elapsed)}</span>
            <span className={remaining < 10 && cur ? "countdown warn" : "countdown"}>-{fmtDur(remaining)}</span>
            <span>{fmtDur(cur?.duration ?? 0)}</span>
          </div>
          <div className="row gap">
            <button className="btn danger" onClick={skip} disabled={busy || !cur}>Skip ▶▶</button>
            <a className="btn" href="/stream.m3u">Listen (M3U)</a>
            {cur?.track_id && <span className="muted mono">id {cur.track_id}</span>}
          </div>
          {msg && <div className="error">{msg}</div>}
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <h3>Coming up</h3>
          <table className="table">
            <tbody>
              {(np?.next ?? []).slice(0, 8).map((n) => (
                <tr key={`${n.entry_id}`}>
                  <td className="mono time">{fmtTime(n.start)}</td>
                  <td><TypeBadge type={n.type} /></td>
                  <td>
                    <div className="t-title">{n.title}</div>
                    <div className="t-artist">{n.artist}</div>
                  </td>
                  <td className="mono right">{fmtDur(n.duration)}</td>
                  <td>{n.hard && <span className="tag" title="Hard-timed">⏱</span>}</td>
                </tr>
              ))}
              {!np?.next?.length && (
                <tr><td className="muted">The log is empty. Create a clock and assign it in the Grid.</td></tr>
              )}
            </tbody>
          </table>
        </div>
        <div className="card">
          <h3>Recently aired</h3>
          <table className="table">
            <tbody>
              {(history ?? []).map((h) => (
                <tr key={h.id} className={h.status === "playing" ? "row-live" : ""}>
                  <td className="mono time">{fmtTime(h.started_at)}</td>
                  <td><TypeBadge type={h.slot_type} /></td>
                  <td>
                    <div className="t-title">{h.title}</div>
                    <div className="t-artist">{h.artist}</div>
                  </td>
                  <td className="mono right">{fmtDur(h.duration)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h3>PAD output (live ICY metadata)</h3>
        <pre className="icy">{np?.icy ?? "—"}</pre>
      </div>
    </div>
  );
}
