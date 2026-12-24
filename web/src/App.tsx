import { type FormEvent, useCallback, useEffect, useState } from 'react';
import { ApiError, api, type Order, type Run, type Session, type Step } from './api';

const REFRESH_MS = 3000;

const RUN_STATUS: Record<Run['status'], string> = {
  queued: 'Queued',
  running: 'Agent at work',
  waiting: 'Waiting for a person',
  decided: 'Decided',
  done: 'Done',
  failed: 'Needs a planner',
};

const words = (text: string) => text.replaceAll('_', ' ');
const money = (amount: number) => amount.toLocaleString('en-US', { minimumFractionDigits: 2 });
const message = (error: unknown) => (error instanceof Error ? error.message : 'Something went wrong.');

export function App() {
  const [session, setSession] = useState<Session | null>(null);
  return session ? <Console session={session} onSignOut={() => setSession(null)} /> : <SignIn onSignIn={setSession} />;
}

function SignIn({ onSignIn }: { onSignIn: (session: Session) => void }) {
  const [error, setError] = useState('');

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    try {
      onSignIn(await api.signIn(String(form.get('login')), String(form.get('password'))));
    } catch (e) {
      setError(message(e));
    }
  }

  return (
    <main className="sign-in">
      <h1>Millwright</h1>
      <p>The agent plans repairs. People decide on the risky ones.</p>
      <form onSubmit={submit}>
        <label>
          Name <input name="login" autoComplete="username" required />
        </label>
        <label>
          Password <input name="password" type="password" autoComplete="current-password" required />
        </label>
        {error && <p role="alert">{error}</p>}
        <button type="submit" className="primary">
          Sign in
        </button>
      </form>
    </main>
  );
}

function Console({ session, onSignOut }: { session: Session; onSignOut: () => void }) {
  const [runs, setRuns] = useState<Run[]>([]);
  const [orders, setOrders] = useState<Order[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    try {
      const [newRuns, newOrders] = await Promise.all([api.runs(session), api.orders(session)]);
      setRuns(newRuns);
      setOrders(newOrders);
      setError('');
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onSignOut();
      else setError(message(e));
    }
  }, [session, onSignOut]);

  useEffect(() => {
    void refresh();
    const timer = setInterval(() => !document.hidden && void refresh(), REFRESH_MS);
    return () => clearInterval(timer);
  }, [refresh]);

  // What waits for a person comes first.
  const sorted = [...runs].sort((a, b) => Number(b.status === 'waiting') - Number(a.status === 'waiting'));
  const run = sorted.find((r) => r.run_id === selected) ?? sorted[0];
  const order = orders.find((o) => o.WorkOrderId === run?.work_order_id);

  return (
    <>
      <header>
        <h1>Millwright</h1>
        <span>
          {session.name}, approves up to {money(session.approval_limit)}
        </span>
        <button type="button" onClick={onSignOut}>
          Sign out
        </button>
      </header>
      {error && <p role="alert">{error}</p>}
      <main className="console">
        <nav aria-label="Alarms">
          <h2>Alarms</h2>
          {sorted.length === 0 && <p>No alarms. All machines are running normally.</p>}
          <ul>
            {sorted.map((r) => (
              <li key={r.run_id}>
                <button type="button" aria-current={r === run} onClick={() => setSelected(r.run_id)}>
                  <strong>{r.asset}</strong>
                  <span className={`chip ${r.status}`}>{RUN_STATUS[r.status]}</span>
                  <span>
                    {r.metric} {r.value}, normally {r.normal}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </nav>
        {run && (
          <article>
            {order && <OrderCard key={`${order.WorkOrderId} ${order.Status}`} order={order} session={session} onChange={refresh} />}
            <Steps session={session} run={run} />
          </article>
        )}
      </main>
    </>
  );
}

function OrderCard({ order, session, onChange }: { order: Order; session: Session; onChange: () => Promise<void> }) {
  const [comment, setComment] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function act(change: () => Promise<unknown>) {
    setBusy(true);
    setError('');
    try {
      await change();
      await onChange();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="order" aria-label={`Order ${order.WorkOrderId}`}>
      <h2>
        Order {order.WorkOrderId}: {words(order.Fault)} on {order.Asset} <span className={`chip ${order.Status}`}>{order.Status}</span>
      </h2>
      <p>{order.Notes}</p>
      <dl>
        <div>
          <dt>Parts</dt>
          <dd>{order.Parts ?? 'none'}</dd>
        </div>
        <div>
          <dt>Cost</dt>
          <dd>{money(order.Cost)}</dd>
        </div>
        <div>
          <dt>Technician</dt>
          <dd>{order.Technician ?? 'none'}</dd>
        </div>
        <div>
          <dt>Due</dt>
          <dd>{order.DueOn}</dd>
        </div>
        {order.ApprovedBy && (
          <div>
            <dt>Approved by</dt>
            <dd>{order.ApprovedBy}</dd>
          </div>
        )}
      </dl>
      {order.Status === 'proposed' && (
        <form onSubmit={(e) => e.preventDefault()}>
          {order.NeedsPersonBecause && (
            <p>
              <strong>Needs a person because {order.NeedsPersonBecause}.</strong>
            </p>
          )}
          <label>
            Comment for the agent <input value={comment} onChange={(e) => setComment(e.target.value)} maxLength={400} />
          </label>
          <button type="button" className="primary" disabled={busy} onClick={() => act(() => api.decide(session, order.WorkOrderId, true, comment))}>
            Approve
          </button>
          <button type="button" disabled={busy} onClick={() => act(() => api.decide(session, order.WorkOrderId, false, comment))}>
            Reject
          </button>
        </form>
      )}
      {order.Status === 'approved' && (
        <button type="button" disabled={busy} onClick={() => act(() => api.progress(session, order.WorkOrderId, 'started'))}>
          Start work
        </button>
      )}
      {order.Status === 'started' && (
        <button type="button" disabled={busy} onClick={() => act(() => api.progress(session, order.WorkOrderId, 'done'))}>
          Work is done
        </button>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

function Steps({ session, run }: { session: Session; run: Run }) {
  const [steps, setSteps] = useState<Step[]>([]);
  useEffect(() => {
    let current = true;
    api.steps(session, run.run_id).then(
      (s) => current && setSteps(s),
      () => current && setSteps([]),
    );
    return () => {
      current = false;
    };
  }, [session, run.run_id, run.status]);

  return (
    <section>
      <h2>What the agent did</h2>
      <ol className="steps">
        {steps.map((step) => (
          <li key={step.n} className={step.refused ? 'refused' : undefined}>
            {describe(step)}
          </li>
        ))}
      </ol>
      {run.summary && <p>{run.summary}</p>}
    </section>
  );
}

export function describe({ tool, input, output, refused }: Step): string {
  const result = (output ?? {}) as Record<string, unknown>;
  if (refused) {
    const tried = tool === 'set_status' ? `set the order to ${input.status}` : words(tool);
    return `Tried to ${tried}. The database refused: ${result.error}`;
  }
  if (result.error) return `${words(tool)}: ${result.error}`;
  switch (tool) {
    case 'look_at_machine': {
      const off = (result.sensors as { metric: string; sds_from_normal: string }[]).filter((s) => Math.abs(Number(s.sds_from_normal)) > 2);
      return `Looked at ${input.asset}: ${off.map((s) => `${s.metric} is ${Number(s.sds_from_normal).toFixed(0)} standard deviations from normal`).join(', ') || 'all sensors normal'}.`;
    }
    case 'find_parts':
      return `Checked the ${(output as unknown[]).length} parts that fit.`;
    case 'find_technicians':
      return 'Checked who is certified and free.';
    case 'open_work_order':
      return `Opened order ${result.work_order_id}: ${result.parts ?? 'no parts'}, ${money(Number(result.cost))}.`;
    case 'set_status':
      return `Set order ${result.work_order_id} to ${result.status}.`;
    default:
      return 'Finished.';
  }
}
