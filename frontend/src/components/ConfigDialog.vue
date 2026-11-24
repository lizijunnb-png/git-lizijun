<template>
  <el-dialog v-model="state.showConfig" title="服务设置" width="520px">
    <el-form label-width="110px">
      <el-form-item label="服务地址">
        <el-input v-model="state.config.baseUrl" placeholder="http://127.0.0.1:8000" />
      </el-form-item>
      <el-form-item label="API Key">
        <el-input v-model="state.config.apiKey" placeholder="可选，无则留空" />
      </el-form-item>
      <el-form-item label="模型名">
        <el-input v-model="state.config.model" placeholder="qwen2.5-32b-vl" />
      </el-form-item>
      <el-form-item>
        <el-button :loading="testing" @click="onTest">测试连接</el-button>
        <span
          v-if="state.server.hint"
          :style="{ color: state.server.ok ? 'var(--good)' : 'var(--bad)', marginLeft: '10px' }"
        >{{ state.server.hint }}</span>
      </el-form-item>

      <el-divider>教案生成 AI（留空则跟随上方批改服务）</el-divider>
      <el-form-item label="服务地址">
        <el-input v-model="state.config.lessonBaseUrl" placeholder="如 http://192.168.1.9:8002" />
      </el-form-item>
      <el-form-item label="API Key">
        <el-input v-model="state.config.lessonApiKey" placeholder="可选，无则留空" />
      </el-form-item>
      <el-form-item label="模型名">
        <el-input v-model="state.config.lessonModel" placeholder="如 omniedu-27b" />
      </el-form-item>
      <el-form-item>
        <el-button :loading="testingLesson" @click="onTestLesson">测试教案服务</el-button>
        <span
          v-if="lessonHint"
          :style="{ color: lessonOk ? 'var(--good)' : 'var(--bad)', marginLeft: '10px' }"
        >{{ lessonHint }}</span>
      </el-form-item>

      <el-divider>默认批改参数</el-divider>
      <el-form-item label="学科">
        <el-input v-model="state.config.subject" style="max-width: 200px" />
      </el-form-item>
      <el-form-item label="满分">
        <el-input-number v-model="state.config.totalScore" :min="1" :max="1000" />
      </el-form-item>
      <el-form-item label="额外要求">
        <el-input
          v-model="state.config.extraReq"
          type="textarea"
          :rows="2"
          placeholder="可选，针对该学科的批改侧重点"
        />
      </el-form-item>
      <el-form-item label="OCR 状态">
        <span :style="{ color: state.ocr.available ? 'var(--good)' : 'var(--bad)' }">
          {{
            state.ocr.available
              ? 'RapidOCR 可用'
              : '不可用：请 pip install rapidocr-onnxruntime'
          }}
        </span>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="state.showConfig = false">取消</el-button>
      <el-button type="primary" @click="onSave">保存</el-button>
    </template>
  </el-dialog>
</template>

<script setup>
import { ref } from 'vue'
import { state, testServer, testOcr, saveConfig } from '../store.js'
import * as api from '../api.js'

const testing = ref(false)
async function onTest() {
  testing.value = true
  await testServer()
  await testOcr()
  testing.value = false
}

// 教案服务独立测试：填了独立地址才测独立配置，否则测跟随的批改服务
const testingLesson = ref(false)
const lessonOk = ref(false)
const lessonHint = ref('')
async function onTestLesson() {
  const followUp = !state.config.lessonBaseUrl || !state.config.lessonModel
  const cfg = followUp
    ? { baseUrl: state.config.baseUrl, apiKey: state.config.apiKey, model: state.config.model }
    : { baseUrl: state.config.lessonBaseUrl, apiKey: state.config.lessonApiKey || '', model: state.config.lessonModel }
  if (!cfg.baseUrl || !cfg.model) {
    lessonOk.value = false
    lessonHint.value = '请先填写服务地址与模型名'
    return
  }
  testingLesson.value = true
  try {
    const r = await api.checkConnection(cfg)
    lessonOk.value = !!r.reachable
    lessonHint.value = r.hint || (r.reachable ? '连接成功' : '无法连接')
  } catch {
    lessonOk.value = false
    lessonHint.value = '无法连接'
  } finally {
    testingLesson.value = false
  }
}

function onSave() {
  saveConfig()
  state.showConfig = false
}
</script>
