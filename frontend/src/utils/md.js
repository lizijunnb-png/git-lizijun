/**
 * 轻量 Markdown + LaTeX 渲染器（用于教师助手等 LLM 纯文本输出）。
 * 流程：抽取数学段（$$...$$ 与 $...$）占位 -> marked 解析 Markdown ->
 *       KaTeX 渲染回填。公式语法错误时原样回退，不抛异常。
 */
import { marked } from 'marked'
import katex from 'katex'
import 'katex/dist/katex.min.css'

marked.setOptions({ breaks: true, gfm: true })

export function renderMd(src) {
  const text = String(src || '')
  const math = []
  // 先保护 display 公式，再保护 inline 公式
  let t = text.replace(/\$\$([\s\S]+?)\$\$/g, (_, tex) => {
    math.push({ tex: tex.trim(), display: true })
    return `MATHX${math.length - 1}XPLACEHOLDER`
  })
  t = t.replace(/\$([^$\n]+?)\$/g, (_, tex) => {
    math.push({ tex: tex.trim(), display: false })
    return `MATHX${math.length - 1}XPLACEHOLDER`
  })

  let html
  try {
    html = marked.parse(t)
  } catch {
    return text
  }
  html = html.replace(/MATHX(\d+)XPLACEHOLDER/g, (_, i) => {
    const m = math[Number(i)]
    if (!m) return ''
    try {
      return katex.renderToString(m.tex, {
        displayMode: m.display,
        throwOnError: false,
      })
    } catch {
      return m.tex
    }
  })
  return html
}
