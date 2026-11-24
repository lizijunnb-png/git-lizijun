// 真实图片标注冒烟：载入高清图、检查预标注框、画框、旋转
import { chromium } from '../frontend/node_modules/playwright/index.mjs'

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const URL = 'http://127.0.0.1:8300/'

const browser = await chromium.launch({ executablePath: CHROME, headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })

const errors = []
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()) })
page.on('pageerror', (e) => errors.push('PAGEERROR: ' + e.message))

await page.goto(URL, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)

const fileCount = await page.locator('.fitem').count()
const progress = await page.locator('#s-progress').innerText()

// 默认第一张是化学1.jpg（已预标注 14 框）
const boxesFirst = await page.locator('#s-count').innerText()
await page.screenshot({ path: 'label_real1.png' })

// 画一个新框
const box = await page.locator('#cv').boundingBox()
await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
await page.mouse.down()
await page.mouse.move(box.x + box.width / 2 + 120, box.y + box.height / 2 + 80, { steps: 6 })
await page.mouse.up()
await page.waitForTimeout(800)
const boxesAfterDraw = await page.locator('#s-count').innerText()

// 切到数学1（3072x4096 高清图），测载入
await page.keyboard.press('d')
await page.waitForTimeout(600)
await page.keyboard.press('d')
await page.waitForTimeout(600)
await page.keyboard.press('d')
await page.waitForTimeout(600)
await page.keyboard.press('d')
await page.waitForTimeout(2500)
const activeName = await page.locator('.fitem.active .nm').innerText()
const boxesMath1 = await page.locator('#s-count').innerText()
await page.screenshot({ path: 'label_real2.png' })

console.log('FILES:', fileCount, '| PROGRESS:', progress)
console.log('化学1 预标注框数:', boxesFirst, '| 画框后:', boxesAfterDraw)
console.log('当前图:', activeName, '| 数学1 预标注框数:', boxesMath1)
console.log('CONSOLE_ERRORS:', JSON.stringify(errors))

await browser.close()
