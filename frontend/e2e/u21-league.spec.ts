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
});
