// 标注工具浏览器冒烟测试：验证页面挂载、图片载入、画框交互
import { chromium } from '../frontend/node_modules/playwright/index.mjs'

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const URL = process.env.URL || 'http://127.0.0.1:8300/'

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })

const errors = []
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
page.on('pageerror', (e) => errors.push('PAGEERROR: ' + e.message))

await page.goto(URL, { waitUntil: 'networkidle' })
await page.waitForTimeout(1500)

const fileCount = await page.locator('.fitem').count()
const progress = await page.locator('#s-progress').innerText()
const title = await page.title()

// 在画布上画一个新框
const box = await page.locator('#cv').boundingBox()
if (box) {
  await page.mouse.move(box.x + 260, box.y + 180)
  await page.mouse.down()
  await page.mouse.move(box.x + 460, box.y + 260, { steps: 8 })
  await page.mouse.up()
  await page.waitForTimeout(900) // 等自动保存
}

const countAfter = await page.locator('#s-count').innerText()
const boxItems = await page.locator('.bitem').count()
const saveState = await page.locator('#s-save').innerText()

await page.screenshot({ path: 'label_ui.png' })

// 切到下一张（D 键）
await page.keyboard.press('d')
await page.waitForTimeout(900)
const activeName = await page.locator('.fitem.active .nm').innerText()

console.log('TITLE:', title)
console.log('FILES:', fileCount)
console.log('PROGRESS:', progress)
console.log('DRAW_BOX -> count:', countAfter, '| list items:', boxItems, '| save state:', saveState)
console.log('NEXT_IMAGE:', activeName)
console.log('CONSOLE_ERRORS:', JSON.stringify(errors))

await browser.close()
