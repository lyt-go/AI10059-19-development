const { chromium } = require('playwright');

(async () => {
  const browser = await chromium.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-gpu'],
  });
  const page = await browser.newPage();
  await page.setContent('<div id="t">你好 <em>强调</em> &lt;script&gt;</div>');
  const text = await page.locator('#t').innerText();
  const tree = await page.locator('#t').evaluate((el) => el.outerHTML);
  console.log('TEXT:', JSON.stringify(text));
  console.log('TREE:', tree);
  await browser.close();
  console.log('PLAYWRIGHT_OK');
})().catch((e) => { console.error(e); process.exit(1); });
