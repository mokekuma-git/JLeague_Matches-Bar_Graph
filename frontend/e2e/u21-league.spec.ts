import { test, expect } from './helpers/test-base';
import { waitForRender, assertInvariants } from './helpers/invariants';

test.describe('U-21 J.League', () => {
  test('shows EAST and WEST side by side with only their own clubs', async ({ page }) => {
    await page.goto('/matches.html?competition=U21_League&season=26-27');
    await waitForRender(page);

    const groups = page.locator('#box_container .group_wrapper');
    await expect(groups).toHaveCount(2);
    await expect(groups.nth(0).locator('.group_label')).toHaveText('グループEAST');
    await expect(groups.nth(1).locator('.group_label')).toHaveText('グループWEST');

    // 11 clubs in all: an interleague opponent must not get a second column.
    const tables = page.locator('table.ranktable');
    await expect(tables).toHaveCount(2);
    await expect(tables.nth(0).locator('tbody tr')).toHaveCount(6);
    await expect(tables.nth(1).locator('tbody tr')).toHaveCount(5);

    await assertInvariants(page);
    await expect(page.locator('#warning_msg')).toBeHidden();
  });

  test('offers the playoff round as a stage of the same season', async ({ page }) => {
    await page.goto('/matches.html?competition=U21_League&season=26-27');
    await waitForRender(page);
    await page.selectOption('#stage_key', 'U21_PO');

    await expect(page.locator('.bracket-section-summary'))
      .toHaveText(['準決勝・決勝', '3位決定戦', '5位決定戦', '7位決定戦', '9位決定戦']);
    await expect(page.locator('.bracket-section').first().locator('.bracket-match')).toHaveCount(3);
    await expect(page).toHaveURL(/competition=U21_PO&season=26-27$/);
  });
});
