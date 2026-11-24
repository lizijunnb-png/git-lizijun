<template>
  <el-dialog
    v-model="visible"
    class="marks-modal"
    width="92%"
    top="4vh"
    :title="title"
  >
    <div v-if="!urls.length" class="marks-empty">
      找不到该批次的照片（批次可能已被删除或改名），无法显示标注。
    </div>
    <div v-for="(url, idx) in urls" :key="idx" class="marks-page">
      <div class="marks-caption">第 {{ idx + 1 }} 张 · {{ pageMarks(idx).length }} 个批改点</div>
      <div class="marks-row">
        <div class="marks-photo">
          <img :src="url" @load="(e) => onImgLoad(idx, e)" />
          <template v-if="imgDims[idx]">
            <div
              v-for="(m, i) in pageMarks(idx)"
              :key="'b' + i"
              :class="['mark-box', m.kind === 'good' ? 'good' : '']"
              :style="boxStyle(m, idx)"
              @pointerdown="(e) => onBoxDown(e, m, idx)"
            ></div>
            <div
              v-for="(m, i) in pageMarks(idx)"
              :key="'n' + i"
              :class="['mark-num', m.kind === 'good' ? 'good' : '']"
              :style="numStyle(m, idx)"
            >{{ i + 1 }}</div>
          </template>
          <el-button
            size="small"
            style="position: absolute; right: 10px; bottom: 10px"
            @click="exportPage(idx)"
          >导出图片</el-button>
        </div>

        <div class="marks-list">
          <div class="list-title">
            <label class="show-good-toggle">
              <input type="checkbox" v-model="showGood" />
              显示亮点
            </label>
            批改意见（序号对应图片上的圈注 · 文字可编辑 / 类型可切换 / 圈注可拖动 / 可删除）
          </div>
          <div class="mark-items">
            <div v-if="!pageMarks(idx).length" class="marks-list-empty">
              本张照片没有定位到批改点
            </div>
            <div
              v-for="(m, i) in pageMarks(idx)"
              :key="'i' + i"
              :class="['mark-item', m.kind === 'good' ? 'good' : '']"
            >
              <div class="idx">{{ i + 1 }}</div>
              <div class="mk-body">
                <div class="mk-kind">{{ (m.cont ? '接上张 · ' : '') + (m.kind === 'good' ? '亮点' : '需改进') }}</div>
                <div class="mk-text" v-if="!m._editing">{{ m.label }}</div>
                <textarea
                  v-else
                  class="mk-edit"
                  v-model="m.label"
                  @blur="m._editing = false"
                  @keydown.ctrl.enter="m._editing = false"
                  @keydown.esc="m._editing = false"
                ></textarea>
                <div class="ops">
                  <button @click="m._editing = true">编辑</button>
                  <button @click="toggleKind(m)">改类型</button>
                  <button class="del" @click="delMark(m)">删除</button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </el-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { state, photoUrls } from '../store.js'
import { exportAnnotated } from '../utils/marks.js'

// 默认只圈出"需改进"的题；勾选后回看亮点/鼓励项
const showGood = ref(false)

const visible = computed({
  get: () => !!state.markResult,
  set: (v) => {
    if (!v) state.markResult = null
  },
})

const title = computed(() =>
  state.markResult ? `批改标注 · ${state.markResult.batch_name}` : '',
)
const urls = computed(() => {
  if (!state.markResult) return []
  const local = photoUrls(state.markResult.batchId)
  const pi = state.markResult.page_images
  // 转正过的页用后端返回的展示图（与圈注坐标同系），未转正的用本地原图
  if (Array.isArray(pi) && pi.length) return pi.map((d, i) => d || local[i] || '')
  return local
})

// 各页图片加载后的真实像素尺寸（用于把绝对坐标换算成百分比）
const imgDims = reactive({})

watch(
  () => state.markResult,
  (v) => {
    if (v) {
      for (const k in imgDims) delete imgDims[k]
    }
  },
)

function pageMarks(idx) {
  if (!state.markResult) return []
  return state.markResult.marks.filter(
    (m) => (m.page || 1) === idx + 1 && (showGood.value || m.kind !== 'good'),
  )
}

function boxStyle(m, idx) {
  const d = imgDims[idx]
  if (!d) return {}
  const [x1, y1, x2, y2] = m.box
  const { w: W, h: H } = d
  const pad = 1.5
  const l = (x1 / W) * 100
  const t = (y1 / H) * 100
  const w = ((x2 - x1) / W) * 100
  const h = ((y2 - y1) / H) * 100
  const bw = Math.max(w + pad * 2, 4)
  const bh = Math.max(h + pad * 2, 4)
  const bl = Math.max(0, Math.min(l - pad, 100 - bw))
  const bt = Math.max(0, Math.min(t - pad, 100 - bh))
  return { left: bl + '%', top: bt + '%', width: bw + '%', height: bh + '%' }
}

function numStyle(m, idx) {
  const s = boxStyle(m, idx)
  return { left: s.left, top: s.top }
}

function onImgLoad(idx, e) {
  imgDims[idx] = { w: e.target.naturalWidth, h: e.target.naturalHeight }
}

function onBoxDown(e, m, idx) {
  e.preventDefault()
  const photoEl = e.currentTarget.parentElement
  const img = photoEl.querySelector('img')
  const pr = photoEl.getBoundingClientRect()
  const W = img.naturalWidth
  const H = img.naturalHeight
  const b = boxStyle(m, idx)
  const l0 = parseFloat(b.left)
  const t0 = parseFloat(b.top)
  const wPct = parseFloat(b.width)
  const hPct = parseFloat(b.height)
  const sx = e.clientX
  const sy = e.clientY
  const move = (ev) => {
    const dx = ((ev.clientX - sx) / pr.width) * 100
    const dy = ((ev.clientY - sy) / pr.height) * 100
    const nl = Math.max(0, Math.min(l0 + dx, 100 - wPct))
    const nt = Math.max(0, Math.min(t0 + dy, 100 - hPct))
    const PAD = 1.5
    // 反算回图片绝对像素坐标（扣回圈注 padding），存回 m.box（与后端坐标系一致）
    m.box = [
      ((nl + PAD) / 100) * W,
      ((nt + PAD) / 100) * H,
      ((nl + wPct - PAD) / 100) * W,
      ((nt + hPct - PAD) / 100) * H,
    ]
  }
  const up = () => {
    document.removeEventListener('pointermove', move)
    document.removeEventListener('pointerup', up)
  }
  document.addEventListener('pointermove', move)
  document.addEventListener('pointerup', up)
}

function toggleKind(m) {
  m.kind = m.kind === 'good' ? 'error' : 'good'
}
function delMark(m) {
  const arr = state.markResult.marks
  const k = arr.indexOf(m)
  if (k > -1) arr.splice(k, 1)
}
function exportPage(idx) {
  exportAnnotated({
    url: urls.value[idx],
    marks: pageMarks(idx),
    batchName: state.markResult.batch_name,
    photoIdx: idx,
  })
}
</script>
