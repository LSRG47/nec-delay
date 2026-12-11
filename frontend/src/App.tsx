import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import "./App.css";
import LiveBoard from "./LiveBoard";

const API = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

type Station = { id: number; name: string };
type Dest = { id: number; name: string; stops_ahead: number; approximate: boolean };
type Prediction = {
  from: string;
  to: string;
  stops_ahead: number;
  scheduled_minutes: number;
  delay_now_minutes: number;
  predicted_delay_minutes: number;
  carry_forward_guess_minutes: number;
  approximate: boolean;
};
type Live = { latest_snapshot?: string; trains?: number; message?: string };

export default function App() {
  const [stations, setStations] = useState<Station[]>([]);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [delay, setDelay] = useState(5);
  const [result, setResult] = useState<Prediction | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [live, setLive] = useState<Live | null>(null);
  const [dests, setDests] = useState<Dest[]>([]);

  useEffect(() => {
    fetch(`${API}/stations`)
      .then((r) => r.json())
      .then(setStations)
      .catch(() => setError("Can't reach the API. Is it running?"));

    const loadLive = () =>
      fetch(`${API}/live/summary`)
        .then((r) => r.json())
        .then(setLive)
        .catch(() => setLive(null));
    loadLive();
    const timer = setInterval(loadLive, 30_000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    setTo("");
    setDests([]);
    setResult(null);
    if (!from) return;
    fetch(`${API}/destinations?from_stop=${encodeURIComponent(from)}`)
      .then((r) => r.json())
      .then(setDests)
      .catch(() => setDests([]));
  }, [from]);

  async function predict(e: FormEvent) {
    e.preventDefault();
    setError("");
    setResult(null);
    setLoading(true);
    try {
      const params = new URLSearchParams({ now_stop: from, target_stop: to, now_delay: String(delay) });
      const r = await fetch(`${API}/predict?${params}`);
      const body = await r.json();
      if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Check your inputs.");
      setResult(body);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <main className="page">
      <header>
        <h1>NEC Delay</h1>
        <p className="muted">How late will your NJ Transit Northeast Corridor train be a few stops from now?</p>
      </header>

      <LiveBoard api={API} />

      <h2>Predict a trip</h2>
      <form className="card" onSubmit={predict}>
        <label>
          Train just left
          <select value={from} onChange={(e) => setFrom(e.target.value)} required>
            <option value="">Choose a station</option>
            {stations.map((s) => (
              <option key={s.id} value={s.name}>{s.name}</option>
            ))}
          </select>
        </label>
        <label>
          Your station
          <select value={to} onChange={(e) => setTo(e.target.value)} required disabled={!from}>
            <option value="">
              {!from ? "Pick the first station" : dests.length === 0 ? "No predictions from this station" : "Choose a station"}
            </option>
            {dests.map((d) => (
              <option key={d.id} value={d.name}>
                {d.name} ({d.stops_ahead} {d.stops_ahead === 1 ? "stop" : "stops"}{d.approximate ? ", estimate" : ""})
              </option>
            ))}
          </select>
        </label>
        <label>
          Minutes late right now
          <input type="number" min={0} max={180} value={delay}
                 onChange={(e) => setDelay(Number(e.target.value))} required />
        </label>
        <button disabled={loading || !from || !to}>{loading ? "Predicting..." : "Predict delay"}</button>
      </form>

      {error && <p className="error">{error}</p>}

      {result && (
        <section className="card result">
          <p className="big">{result.approximate ? "≈ " : ""}{result.predicted_delay_minutes} min late</p>
          <p>
            at {result.to}, {result.stops_ahead} {result.stops_ahead === 1 ? "stop" : "stops"} and about{" "}
            {Math.round(result.scheduled_minutes)} scheduled minutes after {result.from}.
          </p>
          {result.approximate && (
            <p className="muted">
              End-of-line estimate: the data has no recorded arrivals at {result.to}, so this is the predicted
              delay at the stop before it.
            </p>
          )}
          <p className="muted">Simple guess (stays as late as now): {result.carry_forward_guess_minutes} min</p>
        </section>
      )}

      <footer className="muted">
        {live?.trains && live.latest_snapshot
          ? `Live feed: tracking ${live.trains} trains, updated ${new Date(live.latest_snapshot).toLocaleTimeString()}. `
          : ""}
        Model trained on 2018–2020 NJ Transit data (average error 2.01 min).
      </footer>
    </main>
  );
}
