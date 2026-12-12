export default async function (page) {
  await page.setViewportSize({ width: 1600, height: 1140 });
  await page.evaluate(() => document.fonts.ready);
  const result = await page.evaluate(() => ({
    title: document.title,
    cards: document.querySelectorAll('.card').length,
    priorities: document.querySelectorAll('.task').length,
    demo: document.body.innerText.includes('DATOS FICTICIOS'),
    overflow: document.documentElement.scrollWidth > window.innerWidth,
    height: document.documentElement.scrollHeight
  }));
  if (result.overflow || result.priorities !== 3 || !result.demo) throw new Error(JSON.stringify(result));
  await page.screenshot({ path: '/home/jaime/Descargas/colapso-probatorio/design/lexcontrol-dashboard-concept.png', fullPage: true });
  return result;
}
