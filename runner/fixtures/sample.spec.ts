import { test, expect } from '@playwright/test';

// 仅使用语义定位（role / placeholder），验证执行服务的语义定位链路可用。
test('客户查询页：语义定位断言', async ({ page }) => {
  const url = process.env.FIXTURE_URL;
  if (!url) throw new Error('FIXTURE_URL env is required');
  await page.goto(url);
  await expect(page.getByRole('heading', { name: '客户查询' })).toBeVisible();
  await expect(page.getByPlaceholder('客户名')).toBeVisible();
  await expect(page.getByRole('button', { name: '查询客户' })).toBeVisible();
});
