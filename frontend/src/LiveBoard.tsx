import { useEffect, useState } from "react";

type BoardStop = {
  stop: string;
  scheduled: string;
  official_eta: string;
  official_delay_minutes: number;
  model_delay_minutes: number | null;
  model_eta: string | null;
  approximate: boolean;
};
type Train = {
  trip_id: string;
  destination: string;
  last_stop: string;
  status: "running" | "starting";
  delay_now_minutes: number;
  stops: BoardStop[];
};
type Board = { snapshot: string | null; trains: Train[] };

const SHOW_STOPS = 4;

function clock(iso: string) {
  return new Date(iso).toLocaleTimeString("en-US", {
    hour: "numeric",
    minute: "2-digit",
    timeZone: "America/New_York",
  });
}

function late(minutes: number) {
  const m = Math.round(minutes);
  if (m > 0) return `+${m} min`;
  if (m < 0) return `${-m} min early`;
  return "on time";
}

function TrainCard({ train }: { train: Train }) {
  const [open, setOpen] = useState(false);
  const stops = open ? train.stops : train.stops.slice(0, SHOW_STOPS);
  const where = train.status === "running" ? `left ${train.last_stop}` : `next stop ${train.last_stop}`;
  return (
    <article className="card train">
      <div className="train-head">
        <strong>To {train.destination}</strong>
        <span className={train.delay_now_minutes >= 5 ? "pill late" : "pill"}>{late(train.delay_now_minutes)}</span>
      </div>
      <p className="muted small">{where}</p>
      <table>
        <thead>
          <tr>
            <th>Stop</th>
            <th>Scheduled</th>
            <th>NJ Transit</th>
            <th>My model</th>
          </tr>
        </thead>
        <tbody>
          {stops.map((s) => {
            const differ =
              s.model_delay_minutes !== null &&
              Math.abs(s.model_delay_minutes - s.official_delay_minutes) >= 2;
            return (
              <tr key={s.stop}>
                <td>{s.stop}</td>
                <td>{clock(s.scheduled)}</td>
                <td>
                  {clock(s.official_eta)} <span className="muted small">{late(s.official_delay_minutes)}</span>
                </td>
                <td className={differ ? "differ" : ""}>
                  {s.model_eta && s.model_delay_minutes !== null ? (
                    <>
                      {s.approximate ? "≈ " : ""}
                      {clock(s.model_eta)} <span className="muted small">{late(s.model_delay_minutes)}</span>
                    </>
                  ) : (
                    <span className="muted">—</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {train.stops.length > SHOW_STOPS && (
        <button className="link" onClick={() => setOpen(!open)}>
          {open ? "Show fewer stops" : `Show all ${train.stops.length} stops`}
        </button>
      )}
    </article>
  );
}

export default function LiveBoard({ api }: { api: string }) {
  const [board, setBoard] = useState<Board | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const load = () =>
      fetch(`${api}/live/trains`)
        .then((r) => {
          if (!r.ok) throw new Error(String(r.status));
          return r.json();
        })
        .then((b: Board) => {
          setBoard(b);
          setFailed(false);
        })
        .catch(() => setFailed(true));
    load();
    const timer = setInterval(load, 30_000);
    return () => clearInterval(timer);
  }, [api]);

  return (
    <section className="board">
      <div className="board-head">
        <h2>Trains running now</h2>
        {board?.snapshot && <span className="muted small">updated {clock(board.snapshot)}</span>}
      </div>
      <p className="muted small">
        Each Northeast Corridor train's next stops: NJ Transit's own prediction next to my model's. Highlighted
        cells are where they disagree by 2+ minutes.
      </p>
      {failed && !board && <p className="error">Can't load live trains right now.</p>}
      {board && board.trains.length === 0 && (
        <p className="card muted">No NEC trains running right now (late night), or the live feed is catching up.</p>
      )}
      {board?.trains.map((t) => <TrainCard key={t.trip_id} train={t} />)}
    </section>
  );
}
