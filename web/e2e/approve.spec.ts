import { execFileSync } from 'node:child_process';
import { expect, test } from '@playwright/test';

const breakMachine = (asset: string, fault: string) =>
  execFileSync('docker', ['compose', 'exec', '-T', 'worker', 'python', '-m', 'millwright', 'break', asset, fault], { cwd: '..' });

test('a sensor alarm becomes a finished repair', async ({ page }) => {
  breakMachine('COMP-02', 'clogged_filter'); // small and safe: the agent books it alone
  breakMachine('PUMP-01', 'seal_leak'); // safety-critical: a person has to approve

  await page.goto('/');
  await page.getByLabel('Name').fill('sam');
  await page.getByLabel('Password').fill('millwright-demo');
  await page.getByRole('button', { name: 'Sign in' }).click();

  const alarms = page.getByRole('navigation', { name: 'Alarms' });
  await expect(alarms.getByRole('button', { name: /COMP-02 Done/ })).toBeVisible({ timeout: 30_000 });
  await alarms.getByRole('button', { name: /PUMP-01 Waiting for a person/ }).click();
  await expect(page.getByText('The database refused')).toBeVisible();
  await page.screenshot({ path: 'screenshots/approval.png' });

  // Sam may look, but his approval counts for nothing.
  await page.getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByRole('alert')).toContainText('higher limit');
  await page.getByRole('button', { name: 'Sign out' }).click();

  await page.getByLabel('Name').fill('meera');
  await page.getByLabel('Password').fill('millwright-demo');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await alarms.getByRole('button', { name: /PUMP-01/ }).click();
  await page.getByLabel('Comment for the agent').fill('Tonight, please');
  await page.getByRole('button', { name: 'Approve' }).click();
  await expect(page.getByText('Approved by Meera (planner). They said: Tonight, please')).toBeVisible({ timeout: 30_000 });
  await page.getByRole('button', { name: 'Start work' }).click();
  await page.getByRole('button', { name: 'Work is done' }).click();
  await expect(page.getByRole('region', { name: /Order/ }).getByText('done', { exact: true })).toBeVisible();
});
