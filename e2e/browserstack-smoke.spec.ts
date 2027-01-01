import { expect, test } from '@playwright/test';

const ADMIN_USER = process.env.E2E_ADMIN_USERNAME || 'admin';
const ADMIN_PASS = process.env.E2E_ADMIN_PASSWORD || 'ci-bstack-admin-password';

test.describe('Booth smoke & a11y', () => {
  test('landing renders without overflow or console errors', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    await page.goto('/');
    await expect(page.locator('body')).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflow).toBeLessThanOrEqual(1);
    expect(errors).toEqual([]);
  });

  test('login, modal close stays clickable, and mobile has no overflow', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    await page.goto('/login');
    await page.locator('input[type="text"], input[name="username"]').first().fill(ADMIN_USER);
    await page.locator('input[type="password"]').first().fill(ADMIN_PASS);
    await page.locator('button[type="submit"]').first().click();

    await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 20_000 });
    await expect(page.locator('body')).toBeVisible();

    // Open Vault modal, close via Escape, and verify body stays clickable.
    const vaultBtn = page.getByRole('button', { name: /vault/i }).first();
    if (await vaultBtn.isVisible().catch(() => false)) {
      await vaultBtn.click();
      await expect(page.getByRole('dialog')).toBeVisible();
      await page.keyboard.press('Escape');
      await page.waitForTimeout(450);
      const pointerEvents = await page.evaluate(() => document.body.style.pointerEvents);
      expect(pointerEvents).not.toBe('none');
      await expect(page.getByRole('dialog')).toHaveCount(0);
    }

    // Check accessible names on visible icon buttons.
    const unlabeledButtons = await page.evaluate(() => {
      return Array.from(document.querySelectorAll('button'))
        .filter((b) => {
          const rect = b.getBoundingClientRect();
          if (rect.width === 0 || rect.height === 0) return false;
          const label =
            (b.getAttribute('aria-label') || '').trim() ||
            (b.getAttribute('title') || '').trim() ||
            (b.textContent || '').trim();
          return !label;
        })
        .map((b) => b.outerHTML.slice(0, 80));
    });
    expect(unlabeledButtons).toEqual([]);

    // Mobile viewport overflow check.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForTimeout(200);
    const mobileOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(mobileOverflow).toBeLessThanOrEqual(1);
    expect(errors).toEqual([]);
  });
});
