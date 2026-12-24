export type RunStatus = 'queued' | 'running' | 'waiting' | 'decided' | 'done' | 'failed';
export type OrderStatus = 'proposed' | 'approved' | 'started' | 'done' | 'cancelled';

export interface Session {
  token: string;
  name: string;
  approval_limit: number;
}

export interface Run {
  run_id: string;
  status: RunStatus;
  work_order_id: number | null;
  summary: string | null;
  created_at: string;
  asset: string;
  metric: string;
  value: number;
  normal: number;
}

export interface Step {
  n: number;
  tool: string;
  input: Record<string, unknown>;
  output: unknown;
  refused: boolean;
}

export interface Order {
  WorkOrderId: number;
  Asset: string;
  Area: string;
  Fault: string;
  Status: OrderStatus;
  Cost: number;
  Technician: string | null;
  DueOn: string;
  Notes: string;
  Parts: string | null;
  CreatedBy: string;
  ApprovedBy: string | null;
  NeedsPersonBecause: string | null;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(path: string, token?: string, body?: unknown): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method: body === undefined ? 'GET' : 'POST',
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new ApiError(response.status, typeof answer.detail === 'string' ? answer.detail : `The server answered ${response.status}.`);
  }
  return answer as T;
}

export const api = {
  signIn: (login: string, password: string) => call<Session>('/login', undefined, { login, password }),
  runs: (s: Session) => call<Run[]>('/runs', s.token),
  steps: (s: Session, run: string) => call<Step[]>(`/runs/${run}/steps`, s.token),
  orders: (s: Session) => call<Order[]>('/orders?open_only=false', s.token),
  decide: (s: Session, order: number, approve: boolean, comment: string) =>
    call<unknown>(`/orders/${order}/decision`, s.token, { approve, comment: comment || null }),
  progress: (s: Session, order: number, status: 'started' | 'done') => call<unknown>(`/orders/${order}/status`, s.token, { status }),
};
