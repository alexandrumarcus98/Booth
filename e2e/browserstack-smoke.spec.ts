import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

const ADMIN_USER = process.env.E2E_ADMIN_USERNAME || 'admin';
const ADMIN_PASS = process.env.E2E_ADMIN_PASSWORD || 'ci-bstack-admin-password';

async function checkHorizontalOverflow(page: Page, label: string) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - window.innerWidth,
  );
  expect(overflow, `${label}: horizontal overflow ${overflow}px`).toBeLessThanOrEqual(1);
}

async function runAxe(page: Page, label: string) {
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze();

  const summary = results.violations.map((v) => ({
    id: v.id,
    impact: v.impact,
    help: v.help,
    nodes: v.nodes.slice(0, 3).map((n) => n.target.join(' ')),
  }));
  if (summary.length > 0) {
    console.log(`[axe:${label}]`, JSON.stringify(summary));
  }

  const blocking = results.violations.filter(
    (v) => v.impact === 'critical' || v.impact === 'serious',
  );
  expect(
    blocking.map((v) => `${v.impact}:${v.id} (${v.help})`),
    `${label}: blocking axe violations`,
  ).toEqual([]);
}

async function checkAccessibleButtons(page: Page, label: string) {
  const unlabeled = await page.evaluate(() => {
    return Array.from(document.querySelectorAll('button'))
      .filter((b) => {
        const rect = b.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) return false;
        const name =
          (b.getAttribute('aria-label') || '').trim() ||
          (b.getAttribute('title') || '').trim() ||
          (b.textContent || '').trim();
        return !name;
      })
      .map((b) => b.outerHTML.slice(0, 80));
  });
  expect(unlabeled, `${label}: unlabeled visible buttons`).toEqual([]);
}

async function checkMobileTapTargets(page: Page, label: string) {
  const small = await page.evaluate(() => {
    return Array.from(document.querySelectorAll('button, a'))
      .filter((el) => {
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden') return false;
        const rect = el.getBoundingClientRect();
        if (rect.width === 0 || rect.height === 0) return false;
        return rect.height < 40 || rect.width < 40;
      })
      .map((el) => {
        const rect = el.getBoundingClientRect();
        return `${(el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 30)} (${Math.round(rect.width)}x${Math.round(rect.height)})`;
      });
  });
  if (small.length > 0) {
    console.log(`[tap-targets:${label}]`, small.slice(0, 10));
  }
}

test.describe('Booth smoke, modal regression & a11y', () => {
  test('landing page passes smoke, overflow, and axe checks', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    await page.goto('/');
    await expect(page.locator('body')).toBeVisible();
    await checkHorizontalOverflow(page, 'landing-desktop');
    await checkAccessibleButtons(page, 'landing');
    await runAxe(page, 'landing');
    expect(errors).toEqual([]);
  });

  test('login, modal close stays clickable, nav & axe across core views', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    await page.goto('/login');
    await runAxe(page, 'login');
    await page.locator('input[type="text"], input[name="username"]').first().fill(ADMIN_USER);
    await page.locator('input[type="password"]').first().fill(ADMIN_PASS);
    await page.locator('button[type="submit"]').first().click();

    await page.waitForURL((url) => !url.pathname.startsWith('/login'), { timeout: 20_000 });
    await expect(page.locator('body')).toBeVisible();
    await checkHorizontalOverflow(page, 'home-desktop');
    await checkAccessibleButtons(page, 'home');
    await runAxe(page, 'home');

    // Regression: open Vault modal, close via Escape, confirm background click actually navigates.
    const vaultBtn = page.getByRole('button', { name: /vault/i }).first();
    await expect(vaultBtn).toBeVisible();
    await vaultBtn.click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.keyboard.press('Escape');
    await page.waitForTimeout(450);
    expect(await page.evaluate(() => document.body.style.pointerEvents)).not.toBe('none');
    await expect(page.getByRole('dialog')).toHaveCount(0);

    // Clicking a real nav link immediately after modal close must work.
    const libraryNav = page.getByRole('button', { name: /^library$/i }).or(
      page.getByRole('link', { name: /^library$/i }),
    ).first();
    if (await libraryNav.isVisible().catch(() => false)) {
      await libraryNav.click();
      await page.waitForURL(/\/library/, { timeout: 10_000 });
      await checkHorizontalOverflow(page, 'library-desktop');
      await checkAccessibleButtons(page, 'library');
      await runAxe(page, 'library');
    }

    // Downloads view.
    await page.goto('/downloads');
    await expect(page.locator('body')).toBeVisible();
    await checkHorizontalOverflow(page, 'downloads-desktop');
    await checkAccessibleButtons(page, 'downloads');
    await runAxe(page, 'downloads');

    // Mobile viewport checks on Home.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/');
    await page.waitForTimeout(250);
    await checkHorizontalOverflow(page, 'home-mobile');
    await checkAccessibleButtons(page, 'home-mobile');
    await checkMobileTapTargets(page, 'home-mobile');
    expect(errors).toEqual([]);
  });
});
