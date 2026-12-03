<template>
  <section class="nutrient-pair-panel" data-testid="nutrient-pair-panel">
    <h3 class="dash-title">成对营养盐判据 · 化验录入与更正</h3>
    <p class="panel-hint">
      氮、磷须属同站同次采样（同一采样组）才配成一对；某项化验未出时留空登记，系统按「待补化验」处理，不会把缺值当零，也不会用邻站浓度补齐。
    </p>

    <div class="np-toolbar">
      <label class="np-field">
        <span>站点</span>
        <input v-model="station" data-testid="np-station" placeholder="如 st_42" />
      </label>
      <label class="np-field narrow">
        <span>跟进线</span>
        <input v-model.number="line" type="number" min="0" step="1" data-testid="np-line" />
      </label>
      <button class="btn primary" type="button" data-testid="np-query" :disabled="loading" @click="refresh">
        {{ loading ? '读取中…' : '读取配对判据' }}
      </button>
      <span v-if="message" class="np-message" :class="messageKind" data-testid="np-message">{{ message }}</span>
    </div>

    <!-- 化验录入（允许缺项） -->
    <form class="assay-form" data-testid="assay-form" @submit.prevent="submitAssay">
      <strong class="form-title">录入一组氮磷化验</strong>
      <div class="assay-grid">
        <label><span>站点 *</span><input v-model="assayForm.station" required data-testid="assay-station" /></label>
        <label><span>采样组 *</span>
          <input v-model="assayForm.group" required list="group-options" data-testid="assay-group" placeholder="中午组 / 晚组" />
          <datalist id="group-options">
            <option value="中午组"></option>
            <option value="上午组"></option>
            <option value="下午组"></option>
            <option value="晚组"></option>
          </datalist>
        </label>
        <label><span>采样时间</span><input v-model="assayForm.sampled_at" placeholder="2026-12-03 12:00" data-testid="assay-time" /></label>
        <label><span>硝酸盐浓度</span><input v-model="assayForm.nitrate" placeholder="如 18" data-testid="assay-nitrate" /></label>
        <label><span>磷酸盐浓度（缺项留空）</span><input v-model="assayForm.phosphate" placeholder="如 0.5 / 未出留空" data-testid="assay-phosphate" /></label>
        <label class="wide"><span>备注</span><input v-model="assayForm.remark" data-testid="assay-remark" /></label>
      </div>
      <div class="page-actions">
        <button class="btn primary" type="submit" data-testid="assay-submit" :disabled="saving">{{ saving ? '登记中…' : '登记化验' }}</button>
      </div>
    </form>

    <!-- 配对判据与更正 -->
    <div class="np-section-title">同站同组配对结果（{{ groups.length }}）</div>
    <div v-if="groups.length" class="pair-grid">
      <article
        v-for="(g, idx) in groups"
        :key="g.assay_id ?? idx"
        class="pair-card"
        :class="g.verdict === '触发跟进' ? 'hit' : g.verdict === '待补化验' ? 'supplement' : 'below'"
        :data-testid="`np-card-${idx}`"
      >
        <div class="pair-head">
          <strong>{{ g.station }} · {{ g.group }}</strong>
          <span class="verdict-badge" :class="verdictClass(g.verdict)">{{ g.verdict }}</span>
        </div>
        <div class="pair-meta">化验号 {{ g.assay_no }} ｜ 采样 {{ g.sampled_at || '—' }}</div>
        <div class="pair-values">
          <span>硝酸盐：{{ g.nitrate?.present ? g.nitrate.raw : '缺项' }}</span>
          <span>磷酸盐：{{ g.phosphate?.present ? g.phosphate.raw : '缺项' }}</span>
          <span>N/P = {{ g.ratio_text ?? '—' }}（线 {{ g.line }}）</span>
        </div>
        <div class="pair-reason">{{ g.reason }}</div>

        <div v-if="correctionsOf(g.assay_id).length" class="history-box" data-testid="correction-history">
          <div class="history-title">更正历史（原判据可回溯）</div>
          <div v-for="(c, ci) in correctionsOf(g.assay_id)" :key="ci" class="history-line">
            {{ c.at }}｜{{ c.field }}：{{ c.old_value || '（空）' }} → {{ c.new_value }}（{{ c.operator }}：{{ c.reason }}）
          </div>
        </div>

        <div class="correct-box">
          <div class="correct-title">实验室订正浓度</div>
          <div class="correct-row">
            <select v-model="draft(g.assay_id).field" :data-testid="`correct-field-${g.assay_id}`">
              <option value="磷酸盐浓度">磷酸盐浓度</option>
              <option value="硝酸盐浓度">硝酸盐浓度</option>
              <option value="硅酸盐浓度">硅酸盐浓度</option>
              <option value="氨氮浓度">氨氮浓度</option>
            </select>
            <input v-model="draft(g.assay_id).value" :placeholder="`新值，如 1.5`" :data-testid="`correct-value-${g.assay_id}`" />
            <input v-model="draft(g.assay_id).reason" placeholder="更正原因" class="reason-input" />
            <button
              class="btn small primary"
              type="button"
              :data-testid="`correct-submit-${g.assay_id}`"
              :disabled="busyId === g.assay_id || !draft(g.assay_id).value"
              @click="submitCorrection(g)"
            >{{ busyId === g.assay_id ? '订正中…' : '订正并留痕' }}</button>
          </div>
        </div>
      </article>
    </div>
    <div v-else class="empty-state">该站点暂无营养盐化验记录。</div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { correctAssay, listEntries, loadCriterionGroups, registerAssay } from '@/api/backend-service'

const station = ref('st_42')
const line = ref(20)
const groups = ref<any[]>([])
const loading = ref(false)
const saving = ref(false)
const busyId = ref<number | null>(null)
const message = ref('')
const messageKind = ref<'ok' | 'err'>('ok')

const assayForm = ref({
  station: 'st_42',
  group: '中午组',
  sampled_at: '2026-12-03 12:00',
  nitrate: '18',
  phosphate: '0.5',
  remark: '',
})

const drafts = ref<Record<number, { field: string; value: string; reason: string }>>({})

function draft(id: number) {
  if (!drafts.value[id]) {
    drafts.value[id] = { field: '磷酸盐浓度', value: '', reason: '实验室复核更正' }
  }
  return drafts.value[id]
}

function correctionsOf(assayId: number): any[] {
  const g = groups.value.find((item) => item.assay_id === assayId)
  return g?._corrections ?? []
}

function verdictClass(verdict: string): string {
  if (verdict === '触发跟进') return 'badge-hit'
  if (verdict === '待补化验') return 'badge-supplement'
  return 'badge-below'
}

function showMessage(text: string, kind: 'ok' | 'err' = 'ok') {
  message.value = text
  messageKind.value = kind
}

async function refresh() {
  loading.value = true
  try {
    const board = await loadCriterionGroups(station.value.trim() || 'st_42', Number(line.value) || 20)
    groups.value = board.items ?? []
    // 更正历史在化验记录上，判据看板摘要未带完整 corrections；列表接口的行内有 corrections
    await attachCorrections()
  } catch (error) {
    showMessage(error instanceof Error ? error.message : '判据读取失败', 'err')
  } finally {
    loading.value = false
  }
}

async function attachCorrections() {
  // 判据对象本身不含 corrections 明细；从营养盐列表取行内更正历史
  try {
    const page = await listEntries('nutrient_monitor', { 监测站点: station.value.trim() || 'st_42' })
    const byId: Record<number, any[]> = {}
    for (const row of page.items as any[]) {
      if (Array.isArray(row.corrections)) byId[row.id] = row.corrections
    }
    for (const g of groups.value) {
      g._corrections = byId[g.assay_id] ?? []
    }
  } catch {
    /* 更正历史为辅助信息，失败不阻塞判据展示 */
  }
}

async function submitAssay() {
  saving.value = true
  try {
    const res = await registerAssay({
      station: assayForm.value.station.trim(),
      group: assayForm.value.group.trim(),
      sampled_at: assayForm.value.sampled_at.trim(),
      nitrate: assayForm.value.nitrate.trim() || null,
      phosphate: assayForm.value.phosphate.trim() || null,
      remark: assayForm.value.remark.trim(),
    })
    if (!res.ok) {
      showMessage(res.message || '化验登记失败', 'err')
    } else {
      showMessage(`化验 ${res.entry?.化验编号 ?? ''} 已登记：${res.assessment?.verdict ?? ''}`, 'ok')
      assayForm.value.phosphate = ''
      await refresh()
    }
  } catch (error) {
    showMessage(error instanceof Error ? error.message : '化验登记失败', 'err')
  } finally {
    saving.value = false
  }
}

async function submitCorrection(g: any) {
  const d = draft(g.assay_id)
  if (!d.value) return
  busyId.value = g.assay_id
  try {
    const res = await correctAssay(g.assay_id, {
      field: d.field,
      value: d.value,
      reason: d.reason || '实验室复核更正',
    })
    if (!res.ok) {
      showMessage(res.message || '更正失败', 'err')
    } else {
      showMessage(res.message || '更正已留痕', 'ok')
      d.value = ''
      await refresh()
    }
  } catch (error) {
    showMessage(error instanceof Error ? error.message : '更正失败', 'err')
  } finally {
    busyId.value = null
  }
}

onMounted(refresh)
</script>

<style scoped>
.nutrient-pair-panel {
  background: linear-gradient(135deg, #f0faf4 0%, #eaf6ef 100%);
  border: 1px solid #b7e1c9;
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
}
.panel-hint { margin: 0 0 12px; font-size: 12px; color: #4d6b5a; line-height: 1.6; }
.np-toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; margin-bottom: 12px; }
.np-field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: #2c3e50; }
.np-field.narrow { width: 120px; }
.np-field input { border: 1px solid #c5d3e0; border-radius: 4px; padding: 6px 8px; font-size: 13px; min-width: 180px; }
.np-field.narrow input { min-width: 0; }
.np-message { font-size: 12px; padding: 6px 10px; border-radius: 4px; }
.np-message.ok { background: #e8f8f0; color: #1e8449; border: 1px solid #abebc6; }
.np-message.err { background: #fde8e8; color: #c0392b; border: 1px solid #f5b7b1; }
.assay-form {
  background: #fff;
  border: 1px solid #d6eade;
  border-radius: 6px;
  padding: 12px;
  margin-bottom: 14px;
}
.form-title { display: block; font-size: 13px; color: #1e6b46; margin-bottom: 10px; }
.assay-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 8px 12px;
  margin-bottom: 10px;
}
.assay-grid label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: #34495e; }
.assay-grid label.wide { grid-column: 1 / -1; }
.assay-grid input, .correct-row select, .correct-row input {
  border: 1px solid #c5d3e0;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 13px;
}
.page-actions { display: flex; gap: 8px; justify-content: flex-end; }
.np-section-title {
  font-size: 13px; font-weight: 700; color: #1e6b46;
  margin: 14px 0 8px; padding-left: 8px; border-left: 3px solid #27ae60;
}
.pair-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 10px; }
.pair-card {
  background: #fff; border-radius: 6px; padding: 12px;
  border-left: 4px solid #95a5a6; display: flex; flex-direction: column; gap: 6px; font-size: 12px;
}
.pair-card.hit { border-left-color: #e74c3c; }
.pair-card.below { border-left-color: #27ae60; }
.pair-card.supplement { border-left-color: #f39c12; }
.pair-head { display: flex; justify-content: space-between; align-items: center; }
.pair-head strong { font-size: 14px; color: #1b2631; }
.verdict-badge { font-size: 11px; padding: 2px 8px; border-radius: 10px; white-space: nowrap; }
.badge-hit { background: #fde8e8; color: #c0392b; }
.badge-below { background: #e8f8f0; color: #1e8449; }
.badge-supplement { background: #fef5e7; color: #b9770e; }
.pair-meta { color: #7f8c8d; font-size: 11px; }
.pair-values { display: flex; flex-wrap: wrap; gap: 4px 12px; color: #34495e; }
.pair-reason { color: #5d6d7e; line-height: 1.5; }
.history-box { background: #fbfcfd; border: 1px solid #e5eef5; border-radius: 5px; padding: 6px 8px; }
.history-title { font-size: 11px; font-weight: 700; color: #7f8c8d; margin-bottom: 3px; }
.history-line { font-size: 11px; color: #8a6d3b; line-height: 1.6; word-break: break-all; }
.correct-box { border-top: 1px dashed #d6e4f0; padding-top: 8px; margin-top: 2px; }
.correct-title { font-size: 11px; font-weight: 700; color: #5d6d7e; margin-bottom: 6px; }
.correct-row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.correct-row select { width: 150px; }
.correct-row input { flex: 1; min-width: 100px; }
.correct-row .reason-input { min-width: 140px; flex: 2; }
.btn.small { padding: 4px 10px; font-size: 12px; }
.empty-state { color: #95a5a6; font-size: 12px; padding: 14px; text-align: center; background: #fff; border-radius: 6px; }
</style>
