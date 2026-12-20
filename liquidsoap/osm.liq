#!/usr/bin/liquidsoap
# SPDX-License-Identifier: GPL-3.0-or-later
#
# OpenStationManager playout script (Liquidsoap 2.1 - 2.2; Debian 12 ships 2.1).
#
# The OSM backend decides *what* plays; this script only plays it:
#   * OSM pushes items into the request queue over the telnet server
#     ("osm_queue.push annotate:osm_entry=...:/path/file.mp3").
#   * Each time an item starts we tell OSM (POST /api/playout/started), which
#     updates the log and the PAD metadata and pushes the next item.
#   * If OSM has nothing (or is down) an emergency playlist keeps us on air.
#   * The top-of-hour file waits in its own queue ("osm_toh") and starts at
#     exactly hh:00:00, fading out whatever is on air.
#   * Output is MP3 128 kbit/s pushed to OSM's stream relay, which adds the
#     ICY metadata (StreamTitle/StreamUrl/inf/track_info/UTC) for the PAD service.

def env(name, default) =
  environment.get(default=default, name)
end

api          = env("OSM_API", "http://127.0.0.1:8000")
token        = env("OSM_PLAYOUT_TOKEN", "")
emergency    = env("OSM_EMERGENCY_DIR", "/var/lib/osm/emergency")
src_host     = env("OSM_SOURCE_HOST", "127.0.0.1")
src_port     = int_of_string(env("OSM_SOURCE_PORT", "8010"))
src_password = env("OSM_SOURCE_PASSWORD", "hackme")
station      = env("OSM_STATION_NAME", "Open Station")

settings.log.stdout.set(true)
settings.log.file.set(false)
settings.log.level.set(3)
settings.server.telnet.set(true)
settings.server.telnet.bind_addr.set("127.0.0.1")
settings.server.telnet.port.set(int_of_string(env("OSM_TELNET_PORT", "1234")))

# ------------------------------------------------------------------ sources
queue = request.queue(id="osm_queue")
queue = cue_cut(queue)

def notify(m) =
  entry = m["osm_entry"]
  title = url.encode(m["title"])
  artist = url.encode(m["artist"])
  target = "#{api}/api/playout/started?entry=#{entry}&title=#{title}&artist=#{artist}"
  # Do the HTTP call off the streaming thread so a slow API cannot glitch audio.
  thread.run(fast=false, {
    ignore(http.post(headers=[("X-OSM-Token", token)], timeout=5., data="", target))
  })
end

safety = playlist(id="emergency", mode="randomize", reload_mode="watch", emergency)

main = fallback(id="osm_main", track_sensitive=true, [queue, safety])
main = on_track(notify, main)
radio = crossfade(duration=3., fade_in=0.3, fade_out=2.5, main)

# ------------------------------------------------------------- top of hour
# OSM pushes the file here shortly before the hour. It only becomes eligible
# during the first 30 seconds of the hour, so it starts exactly on hh:00:00
# (and a push that arrives too late is never aired late).
toh = request.queue(id="osm_toh")
toh = on_track(notify, toh)

toh_fade = 1.

def at_top_of_hour() =
  t = time.local()
  t.min == 0 and t.sec < 30
end

# Once the fade-out is over, drop the interrupted item so the main queue
# carries on with the next item instead of resuming it mid-way.
def cut_main(_) =
  thread.run(delay=toh_fade +. 0.5, { source.skip(main) })
end
toh = on_track(cut_main, toh)

def into_toh(old, new) =
  add(normalize=false, [new, fade.out(duration=toh_fade, old)])
end

def back_to_main(_, new) =
  new
end

radio = switch(
  id="osm_switch",
  track_sensitive=false,
  transitions=[into_toh, back_to_main],
  [(at_top_of_hour, toh), ({true}, radio)]
)
radio = mksafe(radio)

# ------------------------------------------------------------------ control
def skip_cmd(_) =
  source.skip(radio)
  "OK"
end
server.register(namespace="osm", description="Skip the item on air.", usage="skip", "skip", skip_cmd)

# ------------------------------------------------------------------ output
output.icecast(
  %mp3(bitrate=128, samplerate=44100, stereo=true, id3v2=false),
  id="osm_stream",
  host=src_host,
  port=src_port,
  password=src_password,
  mount="/live",
  name=station,
  radio
)
