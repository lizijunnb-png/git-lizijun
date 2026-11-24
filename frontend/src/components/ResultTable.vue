<template>
  <div class="card">
    <div class="card-title">
      <el-icon><DataAnalysis /></el-icon>
      <span>批改结果</span>
      <div style="flex: 1"></div>
      <el-button size="small" :icon="Download" :disabled="!state.results.length" @click="exportCsv">
        导出 CSV
      </el-button>
    </div>

    <div class="stats" v-if="state.results.length">
      <div class="stat"><div class="v">{{ stats.total }}</div><div class="l">批次总数</div></div>
      <div class="stat"><div class="v" style="color: var(--good)">{{ stats.ok }}</div><div class="l">成功</div></div>
      <div class="stat"><div class="v" style="color: var(--bad)">{{ stats.fail }}</div><div class="l">失败</div></div>
      <div class="stat"><div class="v">{{ stats.avg }}</div><div class="l">平均分</div></div>
    </div>

    <el-empty v-if="!state.results.length" description="还没有批改结果，请在左侧添加批次后点击「开始批改」" />

    <el-table v-else :data="state.results" border style="width: 100%">
      <el-table-column label="批次" min-width="160">
        <template #default="{ row }">
          <div class="bname">{{ row.batch_name }}</div>
          <div style="font-size: 12px; color: var(--text-dim)">
            {{ row.photo_count }} 张 · {{ row.subject }} · 满分 {{ row.totalScore }}
          </div>
        </template>
      </el-table-column>

      <el-table-column label="预览" width="190">
        <template #default="{ row }">
          <div class="mini-grid" v-if="urls(row).length">
            <img v-for="u in urls(row).slice(0, 4)" :key="u" :src="u" />
            <div class="more-n" v-if="urls(row).length > 4">+{{ urls(row).length - 4 }}</div>
          </div>
          <div v-else style="width: 84px; height: 44px; background: var(--card2); border-radius: 6px"></div>
        </template>
      </el-table-column>

      <el-table-column label="评分" width="150">
        <template #default="{ row }">
          <template v-if="!row.error">
            <div v-if="row.status === '批改中'" class="live-box">
              <div class="live-head">
                <el-icon class="is-loading"><Loading /></el-icon>
                <span>整页直读进行中</span>
              </div>
              <el-progress
                :percentage="row.expected ? Math.min(99, Math.round(row.questions.length / row.expected * 100)) : 8"
                :stroke-width="8"
                :show-text="false"
              />
              <div class="live-cnt">已读出 {{ row.questions.length }}<template v-if="row.expected">/{{ row.expected }}</template> 道题</div>
            </div>
            <template v-else>
              <el-input-number
                v-model="row.score"
                :min="0"
                :max="row.totalScore"
                :step="0.5"
                size="small"
                controls-position="right"
                style="width: 100%"
              />
              <div style="font-size: 11px; color: var(--text-dim)">满分 {{ row.totalScore }}</div>
            </template>
          </template>
          <span v-else class="score-badge s-bad">失败</span>
        </template>
      </el-table-column>

      <el-table-column label="评语 / 辨认" min-width="260">
        <template #default="{ row }">
          <div v-if="row.error" class="error-text">{{ row.error }}</div>
          <template v-else>
            <div class="comment">{{ row.comment }}</div>
            <div class="recognized" v-if="row.recognized">辨认摘要：{{ row.recognized }}</div>
          </template>
        </template>
      </el-table-column>

      <el-table-column type="expand">
        <template #default="{ row }">
          <div class="qdetail" v-if="row.questions && row.questions.length">
            <div v-for="(q, i) in row.questions" :key="i" class="qd-item" :class="{ wrong: !q.correct }">
              <div class="qd-head">
                <span class="qd-no">题 {{ q.no || i + 1 }}</span>
                <span class="qd-verdict" :class="q.correct ? 'ok' : 'bad'">{{ q.correct ? '正确' : '有误' }}</span>
                <span class="qd-tag" v-if="q.tag">{{ q.tag }}</span>
                <span class="qd-comment" v-if="q.comment">{{ q.comment }}</span>
              </div>
              <div class="qd-row"><b>题干</b>{{ q.stem }}</div>
              <div class="qd-row" v-if="q.answer"><b>学生作答</b>{{ q.answer }}</div>
              <div class="qd-row" v-if="q.correct_answer"><b>正确答案</b>{{ q.correct_answer }}</div>
            </div>
          </div>
          <div v-else class="qdetail-empty">
            {{ row.error ? '批改失败，无明细' : (row.mode === 'fullpage' ? (row.status === '批改中' ? '题目转写中，读出后自动出现在这里...' : '切题批改无逐题转写明细，请点「标注视图」查看') : '切题批改无逐题转写明细，请点「标注视图」查看') }}
          </div>
        </template>
      </el-table-column>

      <el-table-column label="操作" width="110">
        <template #default="{ row }">
          <el-button v-if="row.status === '批改中'" size="small" type="danger" plain @click="stop(row)">停止</el-button>
          <el-button v-else-if="!row.error && row.mode !== 'fullpage'" size="small" @click="openMarks(row)">标注视图</el-button>
          <span v-else-if="row.mode === 'fullpage'" class="fp-flag">{{ row.status || '整页直读' }}</span>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { DataAnalysis, Download, Loading } from '@element-plus/icons-vue'
import { state, photoUrls, exportCsv, stopGrading } from '../store.js'

const stats = computed(() => {
  const rs = state.results
  const ok = rs.filter((r) => !r.error)
  const scores = ok.map((r) => r.score).filter((s) => typeof s === 'number')
  const avg = scores.length ? (scores.reduce((a, c) => a + c, 0) / scores.length).toFixed(1) : '-'
  return { total: rs.length, ok: ok.length, fail: rs.length - ok.length, avg }
})

function urls(row) {
  return photoUrls(row.batchId)
}
function openMarks(row) {
  state.markResult = row
}
function stop(row) {
  stopGrading(row)
}
</script>

<style scoped>
.qdetail { padding: 4px 12px; }
.qd-item { border-left: 3px solid var(--good, #67c23a); padding: 6px 10px; margin-bottom: 8px; background: var(--card2, #f7f8fa); border-radius: 6px; }
.qd-item.wrong { border-left-color: var(--bad, #f56c6c); }
.qd-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 4px; }
.qd-no { font-weight: 600; }
.qd-verdict { font-size: 12px; padding: 1px 8px; border-radius: 10px; color: #fff; }
.qd-verdict.ok { background: var(--good, #67c23a); }
.qd-verdict.bad { background: var(--bad, #f56c6c); }
.qd-tag { font-size: 12px; color: var(--warn, #e6a23c); }
.qd-comment { font-size: 13px; color: var(--text-dim, #6b7280); }
.qd-row { font-size: 13px; line-height: 1.6; margin-top: 2px; white-space: pre-wrap; }
.qd-row b { color: var(--text-dim, #6b7280); font-weight: 500; margin-right: 8px; }
.qdetail-empty { padding: 8px 12px; font-size: 13px; color: var(--text-dim, #6b7280); }
.fp-flag { font-size: 12px; color: var(--text-dim, #6b7280); }
.live-box { width: 100%; }
.live-head { display: flex; align-items: center; gap: 6px; font-size: 13px; color: var(--primary, #409eff); margin-bottom: 6px; }
.live-cnt { font-size: 12px; color: var(--text-dim, #6b7280); margin-top: 4px; }
</style>
