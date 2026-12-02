import { expect, test } from '@playwright/test';

// Exercise the exact destinations emitted by the Telegram approval message.
// A new browser must still authenticate; the URL itself is never a credential.
for (const [destination,purpose] of [['/mini-app/','studio'],['/mini-app/payments/','payments']]) {
  test('approval button destination resumes safely: '+purpose, async ({page})=>{
    const ticket={status:'pending',url:'https://t.me/RoxyTestBot?start=auth_'+ 'e'.repeat(43),code:'123456',expires_in:300,purpose};
    let current={status:'idle'}, claims=0, starts=0, writes=0;
    await page.route('**/api/v1/**',route=>{
      if(route.request().method()==='POST') writes++;
      return route.fulfill({status:401,json:{detail:'Login required'}});
    });
    // Preserve this regression across the planned cookie-auth rollout: this
    // scenario specifically exercises the existing legacy approval exchange.
    await page.route('**/api/v1/web-auth/**',route=>route.fulfill({status:404,json:{detail:'legacy deployment'}}));
    await page.route('**/api/v1/browser-auth/approval/status',route=>route.fulfill({json:current}));
    await page.route('**/api/v1/browser-auth/approval/start',route=>{
      starts++;
      expect(route.request().postDataJSON()).toEqual({purpose});
      current=ticket;
      return route.fulfill({json:ticket});
    });
    await page.route('**/api/v1/browser-auth/approval/claim',route=>{
      claims++;
      return route.fulfill({json:{ok:true,init_data:'query_id=browser-approval&hash=fixture',expires_in:86400,purpose}});
    });
    await page.goto(destination);
    await expect(page.locator('body')).toHaveAttribute('data-page','login');
    expect(await page.evaluate(()=>sessionStorage.getItem('__roxy_browser_resume_v1'))).toBe(destination);
    expect(await page.evaluate(()=>sessionStorage.getItem('__roxy_browser_init_data_v1'))).toBeNull();
    expect(claims).toBe(0);
    await page.getByRole('button',{name:'Войти через Telegram'}).click();
    await expect(page.locator('.approval-code')).toHaveText('123456');
    await page.route(url=>url.pathname===destination,route=>route.request().isNavigationRequest()
      ? route.fulfill({contentType:'text/html',body:'<h1>Destination reached</h1>'})
      : route.fallback());
    current={...ticket,status:'approved'};
    await expect(page.getByRole('heading',{name:'Destination reached'})).toBeVisible();
    await expect(page).toHaveURL(url=>url.pathname===destination && !url.search);
    expect(await page.evaluate(()=>sessionStorage.getItem('__roxy_browser_resume_v1'))).toBeNull();
    expect(await page.evaluate(()=>JSON.parse(sessionStorage.getItem('__roxy_browser_init_data_v1')).initData)).toBe('query_id=browser-approval&hash=fixture');
    expect(starts).toBe(1);
    expect(claims).toBe(1);
    expect(writes).toBe(0);
  });
}
