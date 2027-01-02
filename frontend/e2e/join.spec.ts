import type { Page } from '@playwright/test';

import { expect, signIn, test } from './fixtures';

/** Card or SEPA, asked only when something is charged today -- not in the year's free months. */
async function howToPay(page: Page) {
  const cost = page.getByRole('region', { name: 'What it costs' });
  await expect(cost).toBeVisible();
  const sepa = page.getByRole('radio', { name: /^SEPA Direct Debit/ });
  if ((await cost.innerText()).includes('Free until')) await expect(sepa).toHaveCount(0);
  else await sepa.click();
}

test.describe('the start page', () => {
  test('says what the portal is, and the two ways in', async ({ page }) => {
    await page.goto('/');

    await expect(page.getByRole('heading', { name: 'Your membership, in one place' })).toBeVisible();
    await page.getByRole('main').getByRole('link', { name: 'Become a member' }).click();
    await expect(page).toHaveURL(/\/join$/);
    await expect(page.getByRole('heading', { name: 'Become a member' })).toBeVisible();
  });

  test('somebody signed in goes on to their account', async ({ page }) => {
    await signIn(page, 'active@example.org');
    await page.goto('/');

    await expect(page).toHaveURL(/\/account$/);
  });
});

/** Which kind of member: the next step comes by itself. */
async function pick(page: Page, kind: RegExp) {
  await page.getByRole('radio', { name: kind }).click();
  await expect(page.getByRole('heading', { name: 'About you' })).toBeVisible();
}

async function next(page: Page, heading: string) {
  await page.getByRole('button', { name: 'Continue' }).click();
  await expect(page.getByRole('heading', { name: heading })).toBeVisible();
}

async function fill(page: Page, fields: [RegExp | string, string][]) {
  for (const [name, value] of fields) {
    await page.getByRole('textbox', { name, exact: true }).fill(value);
  }
}

test.describe('joining', () => {
  test('each step asks only what it needs, said at the field', async ({ page }) => {
    await page.goto('/join');

    await pick(page, /^Student/);
    await page.getByRole('button', { name: 'Continue' }).click();

    await expect(page.getByText('Please choose your programme and the year you started.')).toBeVisible();
    // The first field refused is a choice, the salutation: its first option takes the focus.
    await expect(
      page
        .getByRole('radiogroup', { name: /^Salutation/ })
        .getByRole('radio')
        .first(),
    ).toBeFocused();
    await page.getByRole('button', { name: 'Back' }).click();
    await pick(page, /^Company or partner/);
    await expect(page.getByRole('radio', { name: /^Aviation/ })).toHaveCount(0);
    await expect(page.getByRole('textbox', { name: 'Company', exact: true })).toBeVisible();
  });

  test('a refused programme and the terms box take the focus too', async ({ page }) => {
    await page.goto('/join');

    await pick(page, /^Student/);
    await page.getByRole('radio', { name: 'Ms' }).check();
    await fill(page, [
      [/^First name/, 'Nora'],
      [/^Last name/, 'Newcomer'],
      [/^University email/, 'nora.focus@edu.fh-joanneum.at'],
    ]);
    await page.getByRole('button', { name: 'Continue' }).click();

    // Only the programme is missing: its first option has the focus.
    await expect(page.getByText('Please choose your programme and the year you started.')).toBeVisible();
    await expect(
      page
        .getByRole('radiogroup', { name: /^Programme/ })
        .getByRole('radio')
        .first(),
    ).toBeFocused();

    // A programme without a year: the year's first option.
    await page.getByRole('radio', { name: /^Aviation · Bachelor/ }).click();
    await page.getByRole('button', { name: 'Continue' }).click();
    await expect(
      page.getByRole('radiogroup', { name: 'Year you started' }).getByRole('radio').first(),
    ).toBeFocused();
  });

  test('a new member goes through the steps, sees what it costs, is signed in and goes on to pay', async ({
    page,
  }, testInfo) => {
    const stamp = `${testInfo.project.name}${String(Date.now())}`;
    await page.goto('/join');

    await pick(page, /^Student/);
    await page.getByRole('radio', { name: 'Ms' }).check();
    await fill(page, [
      [/^First name/, 'Nora'],
      [/^Last name/, 'Newcomer'],
      [/^University email/, `nora.${stamp}@edu.fh-joanneum.at`],
    ]);
    await page.getByRole('radio', { name: /^Aviation · Bachelor/ }).click();
    await page
      .locator('label')
      .filter({ hasText: /^2025$/ })
      .click();
    await expect(page.getByText('LAV25')).toBeVisible();
    await expect(page.getByText('NewcomerN_L25')).toBeVisible();
    await next(page, 'How we reach you');
    await fill(page, [
      [/^Private email/, `join-${stamp}@example.org`],
      [/^Phone/, '+43 316 123456'],
      [/^Street/, 'Alte Poststraße'],
      [/^House number/, '149'],
      [/^Postal code/, '8020'],
      [/^City/, 'Graz'],
    ]);
    await next(page, 'Your password');
    await page.getByLabel(/^Password/).fill('a-good-password');
    await next(page, 'Check and join');

    await expect(page.getByRole('region', { name: 'What it costs' })).toContainText('€40.00');
    // A text to accept opens over the form, which keeps where it was.
    await page.locator('label').getByRole('link', { name: 'Statutes' }).click();
    const dialog = page.getByRole('dialog', { name: 'Statutes' });
    await expect(dialog.getByRole('heading', { name: 'Statuten' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(dialog).toBeHidden();
    await howToPay(page);
    // Not accepted yet: the box takes the focus.
    await page.getByRole('button', { name: 'Join and continue to payment' }).click();
    await expect(page.getByRole('checkbox')).toBeFocused();
    await page.getByRole('checkbox').check();
    await page.getByRole('button', { name: 'Join and continue to payment' }).click();

    // Stripe is offline here: the membership stands, and My Account says paying can be resumed.
    // (On 30 and 31 December the portal asks Stripe for no payment page and says why instead.)
    await expect(page).toHaveURL(/\/account$/);
    await expect(
      page.getByText(/payment could not be started|Payments cannot be started in the last days of the year/),
    ).toBeVisible();
    await expect(page.getByRole('link', { name: 'Membership', exact: true })).toBeVisible();
  });

  test('the server’s word on a field takes the form back to its step', async ({
    page,
    watched,
  }, testInfo) => {
    watched.expected.push(/status of 409/);
    await page.goto('/join');

    await pick(page, /^Alumni/);
    await page.getByRole('radio', { name: 'Mr' }).check();
    await fill(page, [
      [/^First name/, 'Anton'],
      [/^Last name/, 'Again'],
    ]);
    await next(page, 'How we reach you');
    await fill(page, [
      // Has an account already.
      [/^Private email/, 'active@example.org'],
      [/^Phone/, '+43 316 123456'],
      [/^Street/, 'Main'],
      [/^House number/, '1'],
      [/^Postal code/, '8010'],
      [/^City/, 'Graz'],
    ]);
    await next(page, 'Your password');
    await page.getByLabel(/^Password/).fill(`another-${testInfo.project.name}`);
    await next(page, 'Check and join');
    await howToPay(page);
    await page.getByRole('checkbox').check();
    await page.getByRole('button', { name: 'Join and continue to payment' }).click();

    const alert = page.getByRole('alert');
    await expect(alert).toContainText('already exists');
    await expect(alert.getByRole('link', { name: 'Sign in' })).toBeVisible();
  });

  test('on a phone nothing sticks out of any step', async ({ page, isMobile }) => {
    test.skip(!isMobile, 'phones only');
    await page.goto('/join');
    const overflow = () =>
      page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

    expect(await overflow()).toBeLessThanOrEqual(0);
    await pick(page, /^Company or partner/);
    expect(await overflow()).toBeLessThanOrEqual(0);
    await page.getByRole('radio', { name: 'Ms' }).check();
    await fill(page, [
      [/^First name/, 'Nora'],
      [/^Last name/, 'Company'],
      ['Company', 'Example Aero GmbH'],
    ]);
    await next(page, 'How we reach you');
    expect(await overflow()).toBeLessThanOrEqual(0);
  });
});

test.describe('a membership for a login without one', () => {
  test('the form has the login’s address', async ({ page }) => {
    await signIn(page);
    await page.goto('/account');

    await page.getByRole('link', { name: 'Become a member' }).click();

    await expect(page).toHaveURL(/\/account\/create-membership$/);
    await expect(page.getByRole('navigation', { name: 'Steps' })).not.toContainText('Password');
    await pick(page, /^Staff/);
    await page.getByRole('radio', { name: 'Mr' }).check();
    await fill(page, [
      [/^First name/, 'Adam'],
      [/^Last name/, 'Admin'],
      [/^Institute email/, 'adam.admin@fh-joanneum.at'],
    ]);
    await next(page, 'How we reach you');
    await expect(page.getByRole('textbox', { name: /^Sign-in email/ })).toHaveValue('admin@example.org');
  });
});

test.describe('back from paying', () => {
  test('thank you, and the way to the account', async ({ page }) => {
    await page.goto('/thank-you?method=checkout&phase=free_period');

    await expect(page.getByText(/free until 31 December/)).toBeVisible();
    await expect(page.getByRole('link', { name: 'Go to My Account' })).toBeVisible();
  });

  test('cancelled: nothing was charged', async ({ page }) => {
    await page.goto('/cancel');

    await expect(page.getByText(/Nothing was charged/)).toBeVisible();
  });
});
