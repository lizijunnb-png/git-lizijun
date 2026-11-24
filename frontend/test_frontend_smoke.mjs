import { chromium } from 'playwright'

const URL = process.env.URL || 'http://localhost:8100/'
const browser = await chromium.launch({
  executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  args: ['--no-sandbox', '--disable-gpu'],
})
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
const errors = []
page.on('console', (m) => {
  if (m.type() === 'error') errors.push(m.text())
})
page.on('pageerror', (e) => errors.push('PAGEERROR: ' + e.message))
try {
  await page.goto(URL, { waitUntil: 'networkidle', timeout: 30000 })
} catch (e) {
  console.log('GOTO_ERROR:', e.message)
}
await page.waitForTimeout(2000)
const mounted = await page.evaluate(() => {
  const app = document.querySelector('#app')
  return !!app && app.children.length > 0
})
const title = await page.title()
const snippet = await page.evaluate(() => {
  const t = document.body.innerText
  return t.length > 700 ? t.slice(0, 700) : t
})
await page.screenshot({ path: 'frontend_smoke.png', fullPage: true })
console.log('TITLE:', title)
console.log('APP_MOUNTED:', mounted)
console.log('CONSOLE_ERRORS:', JSON.stringify(errors, null, 2))
console.log('BODY_TEXT_SNIPPET:', snippet)
await browser.close()
