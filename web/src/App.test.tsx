import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { App, describe as describeStep } from './App';

const run = { run_id: 'r1', status: 'waiting', work_order_id: 1012, summary: 'Seal worn.', created_at: '', asset: 'PUMP-01', metric: 'pressure', value: 4.4, normal: 6.2 };
const order = {
  WorkOrderId: 1012, Asset: 'PUMP-01', Area: 'Boiler house', Fault: 'seal_leak', Status: 'proposed', Cost: 95, Technician: 'Anil', DueOn: '2026-12-02',
  Notes: 'Pressure is low.', Parts: '1 x SEA-PU', CreatedBy: 'agent', ApprovedBy: null, NeedsPersonBecause: 'the machine is safety-critical',
};
const refusal = { n: 1, tool: 'set_status', input: { status: 'approved' }, output: { error: 'Order 1012 needs approval by a person.' }, refused: true };

let requests: { path: string; body: unknown }[];
let answers: Record<string, { status?: number; body: unknown }>;

beforeEach(() => {
  requests = [];
  answers = {
    '/api/login': { body: { token: 't', name: 'Meera', approval_limit: 5000 } },
    '/api/runs': { body: [{ ...run, run_id: 'r2', asset: 'COMP-02', status: 'done', work_order_id: null }, run] },
    '/api/orders?open_only=false': { body: [order] },
    '/api/runs/r1/steps': { body: [refusal] },
    '/api/orders/1012/decision': { body: {} },
  };
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    requests.push({ path, body: init.body ? JSON.parse(String(init.body)) : undefined });
    const { status = 200, body } = answers[path] ?? { status: 404, body: { detail: 'Not found' } };
    return new Response(JSON.stringify(body), { status });
  });
});

afterEach(cleanup);

async function signIn() {
  render(<App />);
  await userEvent.type(screen.getByLabelText('Name'), 'meera');
  await userEvent.type(screen.getByLabelText('Password'), 'secret');
  await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
}

test('shows first what waits for a person, and why', async () => {
  await signIn();
  const alarms = await screen.findAllByRole('listitem');
  expect(alarms[0].textContent).toContain('PUMP-01');
  const card = await screen.findByRole('region', { name: 'Order 1012' });
  expect(within(card).getByText('Needs a person because the machine is safety-critical.')).toBeTruthy();
  expect(await screen.findByText(/The database refused: Order 1012 needs approval by a person/)).toBeTruthy();
});

test('sends the decision with its comment', async () => {
  await signIn();
  await userEvent.type(await screen.findByLabelText('Comment for the agent'), 'After lunch');
  await userEvent.click(screen.getByRole('button', { name: 'Approve' }));
  expect(requests.find((r) => r.path.endsWith('/decision'))?.body).toEqual({ approve: true, comment: 'After lunch' });
});

test('shows why the database refused a decision', async () => {
  answers['/api/orders/1012/decision'] = { status: 409, body: { detail: 'Order 1012 needs approval by a person with a higher limit.' } };
  await signIn();
  await userEvent.click(await screen.findByRole('button', { name: 'Approve' }));
  expect((await screen.findByRole('alert')).textContent).toContain('higher limit');
});

test('signs out when the session has ended', async () => {
  answers['/api/runs'] = { status: 401, body: { detail: 'Sign in again.' } };
  await signIn();
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeTruthy();
});

test('a wrong password is explained', async () => {
  answers['/api/login'] = { status: 401, body: { detail: 'Wrong name or password.' } };
  await signIn();
  expect((await screen.findByRole('alert')).textContent).toBe('Wrong name or password.');
});

test('describes steps in words', () => {
  const step = { n: 1, refused: false };
  expect(describeStep({ ...step, tool: 'open_work_order', input: {}, output: { work_order_id: 7, parts: '2 x BRG-PU', cost: '360.00' } })).toBe('Opened order 7: 2 x BRG-PU, 360.00.');
  expect(describeStep({ ...step, tool: 'look_at_machine', input: { asset: 'P' }, output: { sensors: [{ metric: 'pressure', sds_from_normal: '-7.1' }] } })).toBe('Looked at P: pressure is -7 standard deviations from normal.');
});
