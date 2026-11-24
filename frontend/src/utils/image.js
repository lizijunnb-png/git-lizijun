// 图片处理：压缩（控制边长，避免 vLLM/OCR 二次缩放导致坐标偏差）+ 旋转
// 2400：密排填空页（一页 40+ 行）每行字在 1280 下只剩约 20px 高，手写笔画糊掉，
// 大模型看不清就只能退回按 OCR 文字判错。2400 下单行约 40px，判错质量明显提升。
const MAX_SIDE = 2400 // 最大边长
const MAX_PIXELS = 4500000 // 最大像素数（约 2400x1875）

export function compressImage(file) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const load = (src, w, h) => apply(src, w, h)
    const img = new Image()
    img.onload = () => {
      URL.revokeObjectURL(url)
      apply(img, img.width, img.height)
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      // 解码失败则回退为原文件
      resolve(file)
    }
    img.src = url

    function apply(src, w, h) {
      let tw = w, th = h
      const scale = Math.min(1, MAX_SIDE / Math.max(w, h), Math.sqrt(MAX_PIXELS / Math.max(1, w * h)))
      tw = Math.max(1, Math.round(w * scale))
      th = Math.max(1, Math.round(h * scale))
      const canvas = document.createElement('canvas')
      canvas.width = tw
      canvas.height = th
      const ctx = canvas.getContext('2d')
      if (src && src instanceof Image) ctx.drawImage(src, 0, 0, tw, th)
      else if (src && src.getContext) ctx.drawImage(src, 0, 0, tw, th)
      canvas.toBlob(
        (blob) =>
          resolve(
            blob
              ? new File([blob], file.name.replace(/\.\w+$/, '') + '.jpg', { type: 'image/jpeg' })
              : file,
          ),
        'image/jpeg',
        0.9,
      )
    }
  })
}

export function rotateBlob(blob, deg) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(blob)
    const img = new Image()
    img.onload = () => {
      URL.revokeObjectURL(url)
      const rad = (deg * Math.PI) / 180
      const sin = Math.abs(Math.sin(rad))
      const cos = Math.abs(Math.cos(rad))
      const w = img.width, h = img.height
      const cw = Math.max(1, Math.round(w * cos + h * sin))
      const ch = Math.max(1, Math.round(w * sin + h * cos))
      const canvas = document.createElement('canvas')
      canvas.width = cw
      canvas.height = ch
      const ctx = canvas.getContext('2d')
      ctx.translate(cw / 2, ch / 2)
      ctx.rotate(rad)
      ctx.drawImage(img, -w / 2, -h / 2)
      canvas.toBlob(
        (b) => resolve(b ? new File([b], blob.name || 'rot.jpg', { type: 'image/jpeg' }) : blob),
        'image/jpeg',
        0.9,
      )
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      resolve(blob)
    }
    img.src = url
  })
}
