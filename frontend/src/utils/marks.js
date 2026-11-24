// 圈注坐标与导出工具（与后端坐标系一致：box 为图片绝对像素坐标）

// 把后端返回的绝对像素坐标归一化为百分比（带 padding 收缩，贴合内容、减少遮挡）
export function normalizeBox(box, img) {
  const [x1, y1, x2, y2] = box
  const maxAbs = Math.max(x1, y1, x2, y2)
  const maxDim = Math.max(img.naturalWidth, img.naturalHeight)
  if (maxAbs > maxDim * 1.3) {
    // 模型若误用千分比(0-1000)，自动换算
    return { l: x1 / 10, t: y1 / 10, w: (x2 - x1) / 10, h: (y2 - y1) / 10 }
  }
  return {
    l: (x1 / img.naturalWidth) * 100,
    t: (y1 / img.naturalHeight) * 100,
    w: ((x2 - x1) / img.naturalWidth) * 100,
    h: ((y2 - y1) / img.naturalHeight) * 100,
  }
}

// 导出"作业图在上 + 批注清单在下"的 PNG（图片上只画圈注+序号，文字列入下方清单，互不遮挡）
export function exportAnnotated({ url, marks, batchName, photoIdx }) {
  if (!url) return
  const img = new Image()
  img.onload = () => {
    const W = img.naturalWidth, H = img.naturalHeight
    const mctx = document.createElement('canvas').getContext('2d')
    const fontPx = Math.max(16, Math.round(W * 0.02))
    const lineH = fontPx * 1.6
    const maxTextW = Math.max(320, Math.round(W - 100))
    const pad = 1.5
    const numFont = Math.max(14, Math.round(W * 0.018))
    const badgeR = Math.max(12, numFont * 0.95)
    const kindH = Math.round(fontPx * 0.8) * 1.5

    const wrapText = (text, maxW) => {
      mctx.font = `${fontPx}px "Microsoft YaHei", sans-serif`
      const lines = []
      let cur = ''
      for (const ch of text || '') {
        if (mctx.measureText(cur + ch).width > maxW && cur) {
          lines.push(cur)
          cur = ch
        } else cur += ch
      }
      if (cur) lines.push(cur)
      return lines.length ? lines : ['']
    }
    const items = marks.map((m, i) => {
      const num = i + 1
      const kind = m.kind === 'good' ? 'good' : ''
      const lines = wrapText(m.label || '', maxTextW)
      const textH = lines.length * lineH
      const itemH = Math.max(badgeR * 2 + 12, kindH + textH + 16)
      return { num, kind, lines, itemH, label: m.label || '' }
    })
    const titleH = fontPx * 2.2
    const listPad = 16
    const listH = listPad + titleH + items.reduce((a, it) => a + it.itemH, 0) + 12

    const canvas = document.createElement('canvas')
    canvas.width = W
    canvas.height = H + listH
    const ctx = canvas.getContext('2d')
    ctx.fillStyle = '#FFFFFF'
    ctx.fillRect(0, 0, W, H)
    ctx.drawImage(img, 0, 0)
    // 图片上只画框注 + 序号
    items.forEach((it) => {
      const m = marks[it.num - 1]
      const b = normalizeBox(m.box, img)
      const bw = Math.max(b.w + pad * 2, 4)
      const bh = Math.max(b.h + pad * 2, 4)
      const bl = Math.max(0, Math.min(b.l - pad, 100 - bw))
      const bt = Math.max(0, Math.min(b.t - pad, 100 - bh))
      const bx = (bl / 100) * W
      const by = (bt / 100) * H
      const boxW = (bw / 100) * W
      const boxH = (bh / 100) * H
      const color = it.kind === 'good' ? '#16A34A' : '#DC2626'
      ctx.strokeStyle = color
      ctx.lineWidth = Math.max(2, Math.round(W * 0.0035))
      // 矩形框（小圆角）：比椭圆更贴合题目文字块，也不会切掉行首行尾
      const rad = Math.min(6, boxW / 4, boxH / 4)
      ctx.beginPath()
      if (typeof ctx.roundRect === 'function') {
        ctx.roundRect(bx, by, boxW, boxH, rad)
      } else {
        ctx.rect(bx, by, boxW, boxH)
      }
      ctx.stroke()
      ctx.fillStyle = color
      ctx.beginPath()
      ctx.arc(bx, by, badgeR, 0, Math.PI * 2)
      ctx.fill()
      ctx.fillStyle = '#FFFFFF'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.font = `bold ${numFont}px "Microsoft YaHei", sans-serif`
      ctx.fillText(String(it.num), bx, by)
    })
    // 清单区
    ctx.fillStyle = '#F8FAFC'
    ctx.fillRect(0, H, W, listH)
    ctx.fillStyle = '#0F172A'
    ctx.textAlign = 'left'
    ctx.textBaseline = 'alphabetic'
    ctx.font = `bold ${fontPx}px "Microsoft YaHei", sans-serif`
    ctx.fillText('批改意见（序号对应图片上的圈注）', 16, H + listPad + fontPx)
    let y = H + listPad + titleH
    const xText = 16 + badgeR * 2 + 12
    items.forEach((it) => {
      const color = it.kind === 'good' ? '#16A34A' : '#DC2626'
      const kindTxt = it.kind === 'good' ? '亮点' : '需改进'
      const cyBadge = y + it.itemH / 2
      ctx.fillStyle = color
      ctx.beginPath()
      ctx.arc(16 + badgeR, cyBadge, badgeR, 0, Math.PI * 2)
      ctx.fill()
      ctx.fillStyle = '#FFFFFF'
      ctx.textAlign = 'center'
      ctx.textBaseline = 'middle'
      ctx.font = `bold ${numFont}px "Microsoft YaHei", sans-serif`
      ctx.fillText(String(it.num), 16 + badgeR, cyBadge)
      ctx.textAlign = 'left'
      ctx.textBaseline = 'top'
      ctx.fillStyle = color
      ctx.font = `bold ${Math.round(fontPx * 0.8)}px "Microsoft YaHei", sans-serif`
      ctx.fillText(kindTxt, xText, y + 8)
      ctx.fillStyle = '#1F2937'
      ctx.font = `${fontPx}px "Microsoft YaHei", sans-serif`
      it.lines.forEach((line, i) => {
        ctx.fillText(line, xText, y + 8 + kindH + i * lineH)
      })
      y += it.itemH
    })
    canvas.toBlob((blob) => {
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = `${batchName || '作业'}_第${photoIdx + 1}张_批改标注.png`
      a.click()
    }, 'image/png')
  }
  img.src = url
}
