<template>
  <section class="followup-panel" data-testid="followup-panel">
    <h3 class="dash-title">成对营养盐判据 · 赤潮跟进单</h3>
    <p class="panel-hint">
      同一站、同一次采样的硝酸盐与磷酸盐按氮磷比跟进线配对判定；缺一项有效化验按「待补件」办理，缺值不按零值。
      原跟进提交时冻结原判据，实验室更正浓度后仍可从原单查回。
    </p>

    <div class="fu-toolbar">
      <label class="fu-field">
        <span>站点</span>
        <input v-model="station" data-testid="fu-station" placeholder="如 st_42" />
      </label>
      <label class="fu-field narrow">
        <span>氮磷比跟进线</span>
        <input v-model.number="line" type="number" min="0" step="1" data-testid="fu-line" />
      </label>
      <button class="btn primary" data-testid="fu-query" type="button" :disabled="loading" @click="refreshAll">
        {{ loading ? '读取中…' : '读取判据与跟进单' }}
      </button>
      <button class="btn ghost" data-testid="fu-refresh" type="button" @click="refreshAll">刷新</button>
      <span v-if="message" class="fu-message" :class="messageKind" data-testid="fu-message">{{ message }}</span>
    </div>

    <!-- 成对判据组 -->
    <div class="fu-section-title">成对判据组（{{ groups.length }}）</div>
    <div v-if="groups.length" class="group-grid">
      <article
        v-for="(g, idx) in groups"
        :key="`${g.assay_id}-${idx}`"
        class="group-card"
        :class="g.verdict === '触发跟进' ? 'hit' : g.verdict === '待补化验' ? 'supplement' : 'below'"
        :data-testid="`group-card-${idx}`"
      >
        <div class="group-head">
          <strong>{{ g.station }} · {{ g.group }}</strong>
          <span class="verdict-badge" :class="verdictClass(g.verdict)">{{ g.verdict }}</span>
        </div>
        <div class="group-meta">采样时间：{{ g.sampled_at || '—' }} ｜ 化验号：{{ g.assay_no }}</div>
        <div class="pair-values">
          <span>硝酸盐 <b>{{ slotText(g.nitrate) }}</b></span>
          <span>磷酸盐 <b>{{ slotText(g.phosphate) }}</b></span>
          <span class="ratio">N/P = <b>{{ g.ratio_text ?? '—' }}</b> / 线 {{ g.line }}</span>
        </div>
        <div class="group-reason">{{ g.reason }}</div>
        <div v-if="g.correction_count" class="correction-note">
          该化验已更正 {{ g.correction_count }} 次：原磷值可在跟进单原判据中查回
        </div>
        <div v-if="g.latest_ticket" class="group-ticket">
          最新跟进单：
          <button class="link" type="button" @click="focusTicket(g.latest_ticket.id)">{{ g.latest_ticket.ticket_no }}</button>
          <span class="ticket-status" :class="ticketStatusClass(g.latest_ticket.status)">{{ g.latest_ticket.status }}</span>
        </div>
        <div class="group-actions">
          <button
            v-if="!g.latest_ticket"
            class="btn small primary"
            type="button"
            :data-testid="`submit-followup-${idx}`"
            :disabled="busy === `apply-${idx}`"
            @click="submitFollowup(g, idx)"
          >
            {{ g.verdict === '待补化验' ? '登记为待补件跟进' : '提交原跟进单' }}
          </button>
          <span v-else class="muted">已生成跟进单，见下方工单流转</span>
        </div>
      </article>
    </div>
    <div v-else class="empty-state">该站点暂无营养盐化验配对记录，可先在「营养盐监测」页录入。</div>

    <!-- 跟进单列表 -->
    <div class="fu-section-title">赤潮跟进单（{{ tickets.length }}）</div>
    <div v-if="tickets.length" class="ticket-list">
      <article
        v-for="t in tickets"
        :key="t.id"
        class="ticket-card"
        :class="{ highlighted: highlightId === t.id }"
        :data-testid="`ticket-card-${t.id}`"
      >
        <header class="ticket-head">
          <div>
            <strong data-testid="ticket-no">{{ t.ticket_no }}</strong>
            <span class="ticket-scope">{{ t.station }} · {{ t.group }} ｜ 跟进线 {{ t.line }}</span>
          </div>
          <span class="ticket-status" :class="ticketStatusClass(t.status)" data-testid="ticket-status">{{ t.status }}</span>
        </header>

        <div class="ticket-criteria">
          <div class="crit-col original">
            <span class="crit-label">申请时原判据（冻结）</span>
            <span>
              N/P = <b>{{ t.original_criterion?.ratio_text ?? '—' }}</b>
              （N {{ t.original_criterion?.nitrate?.raw ?? '—' }} / P {{ t.original_criterion?.phosphate?.raw ?? '—' }}）
              <em :class="t.original_criterion?.hit ? 'hit-text' : 'below-text'">{{ t.original_criterion?.verdict ?? '—' }}</em>
            </span>
            <span class="crit-assay">化验号：{{ t.original_criterion?.assay_no ?? '—' }}</span>
          </div>
          <div class="crit-arrow">→</div>
          <div class="crit-col current">
            <span class="crit-label">更正后当前判据</span>
            <span>
              N/P = <b>{{ t.current_criterion?.ratio_text ?? '—' }}</b>
              （N {{ t.current_criterion?.nitrate?.raw ?? '—' }} / P {{ t.current_criterion?.phosphate?.raw ?? '—' }}）
              <em :class="t.current_criterion?.hit ? 'hit-text' : 'below-text'">{{ t.current_criterion?.verdict ?? '—' }}</em>
            </span>
            <span v-if="t.missing_assays?.length" class="missing-text">缺项：{{ t.missing_assays.join('、') }}</span>
          </div>
        </div>

        <div v-if="t.review" class="review-box" data-testid="review-box">
          复查单 <b>{{ t.review.review_no }}</b>（唯一关联）｜状态：
          <span :class="ticketStatusClass(t.review.status)">{{ t.review.status }}</span>
          ｜重试次数：{{ t.review.attempts }}
          <span v-if="t.review.scope?.scope_text" class="scope-text">｜范围：{{ t.review.scope.scope_text }}</span>
        </div>

        <div v-if="t.status === '已上报'" class="report-link-box">
          已引用上报 → 赤潮记录 #{{ t.red_tide_id }}（{{ t.red_tide_no }}）
          <span v-if="t.reference_check?.ok" class="check-ok">引用核对通过：化验号与复查范围一致</span>
        </div>

        <!-- 上报表单 -->
        <form
          v-if="reportOpenId === t.id"
          class="report-form"
          :data-testid="`report-form-${t.id}`"
          @submit.prevent="submitReport(t)"
        >
          <h4>引用跟进单 {{ t.ticket_no }} 办理赤潮上报</h4>
          <div class="report-grid">
            <label><span>发生海域 *</span><input v-model="reportForm.发生海域" required data-testid="report-area" /></label>
            <label><span>优势藻种 *</span><input v-model="reportForm.优势藻种" required data-testid="report-species" /></label>
            <label><span>藻密度 *</span><input v-model="reportForm.藻密度" required data-testid="report-density" /></label>
            <label><span>影响面积</span><input v-model="reportForm.影响面积" /></label>
            <label><span>持续天数</span><input v-model="reportForm.持续天数" /></label>
            <label><span>发现日期</span><input v-model="reportForm.发现日期" /></label>
            <label class="wide"><span>备注说明</span><input v-model="reportForm.备注说明" /></label>
          </div>
          <div class="page-actions">
            <button class="btn" type="button" @click="reportOpenId = null">取消</button>
            <button class="btn primary" type="submit" :disabled="busy === `report-${t.id}`" data-testid="report-submit">
              {{ busy === `report-${t.id}` ? '上报中…' : '核对引用并上报' }}
            </button>
          </div>
          <p v-if="reportMsg" class="fu-message" :class="reportKind" data-testid="report-message">{{ reportMsg }}</p>
        </form>

        <div class="ticket-actions">
          <button
            v-if="t.status === '待受理'"
            class="btn small primary"
            type="button"
            :data-testid="`ticket-action-${t.id}-accept`"
            :disabled="busy === `t-${t.id}`"
            @click="doAction(t, '受理')"
          >受理跟进单</button>
          <button
            v-if="t.status === '待受理'"
            class="btn small"
            type="button"
            :data-testid="`ticket-action-${t.id}-reject`"
            @click="doAction(t, '驳回', { remark: '不符合受理条件' })"
          >驳回</button>
          <button
            v-if="t.status === '待补件'"
            class="btn small primary"
            type="button"
            :data-testid="`ticket-action-${t.id}-supplement`"
            @click="doAction(t, '补全化验')"
          >核对/补全化验</button>
          <button
            v-if="t.status === '已受理' || t.status === '复查中'"
            class="btn small primary"
            type="button"
            :data-testid="`ticket-action-${t.id}-review`"
            @click="doAction(t, '执行复查')"
          >执行复查</button>
          <button
            v-if="t.status === '已受理' || t.status === '复查中'"
            class="btn small"
            type="button"
            :data-testid="`ticket-action-${t.id}-fail`"
            @click="doAction(t, '复查失败', { remark: '模拟复查条件不满足' })"
          >标记复查失败</button>
          <button
            v-if="t.status === '复查失败'"
            class="btn small primary"
            type="button"
            :data-testid="`ticket-action-${t.id}-retry`"
            @click="doAction(t, '重试复查')"
          >失败后重试（同一复查）</button>
          <button
            v-if="t.status === '复查通过'"
            class="btn small primary"
            type="button"
            :data-testid="`ticket-action-${t.id}-report`"
            @click="openReport(t)"
          >引用跟进单上报赤潮</button>
        </div>
      </article>
    </div>
    <div v-else class="empty-state">暂无赤潮跟进单。</div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import {
  createFollowup,
  followupAction,
  listFollowups,
  loadCriterionGroups,
  reportFromFollowup,
} from '@/api/backend-service'

const station = ref('st_42')
const line = ref(20)
const groups = ref<any[]>([])
const tickets = ref<any[]>([])
const loading = ref(false)
const busy = ref('')
const message = ref('')
const messageKind = ref<'ok' | 'err'>('ok')
const highlightId = ref<number | null>(null)

const reportOpenId = ref<number | null>(null)
const reportMsg = ref('')
const reportKind = ref<'ok' | 'err'>('ok')
const reportForm = ref({
  发生海域: 'st_42监测海域',
  优势藻种: '中肋骨条藻',
  藻密度: '1200cells/mL',
  影响面积: '6km²',
  持续天数: '1',
  发现日期: '2026-12-03',
  备注说明: '依据 st_42 中午组成对营养盐判据跟进',
})

function slotText(slot: any): string {
  if (!slot || slot.present === false) return '缺项'
  return String(slot.raw ?? slot.value ?? '—')
}

function verdictClass(verdict: string): string {
  if (verdict === '触发跟进') return 'badge-hit'
  if (verdict === '待补化验') return 'badge-supplement'
  return 'badge-below'
}

function ticketStatusClass(status: string): string {
  if (status === '已上报' || status === '复查通过' || status === '已受理' || status === '待受理') return 'st-ok'
  if (status === '待补件') return 'st-warn'
  if (status === '复查失败' || status === '已驳回') return 'st-err'
  return 'st-muted'
}

function showMessage(text: string, kind: 'ok' | 'err' = 'ok') {
  message.value = text
  messageKind.value = kind
}

async function refreshAll() {
  loading.value = true
  try {
    const [board, ticketPage] = await Promise.all([
      loadCriterionGroups(station.value.trim() || 'st_42', Number(line.value) || 20),
      listFollowups(),
    ])
    groups.value = board.items ?? []
    tickets.value = ticketPage.items ?? []
  } catch (error) {
    showMessage(error instanceof Error ? error.message : '数据读取失败', 'err')
  } finally {
    loading.value = false
  }
}

async function submitFollowup(g: any, idx: number) {
  busy.value = `apply-${idx}`
  try {
    const res = await createFollowup({
      station: g.station,
      group: g.group,
      line: Number(line.value) || 20,
      applicant: '预警员',
      remark: `从赤潮页提交 ${g.station} ${g.group} 成对氮磷判据跟进`,
    })
    if (!res.ok) {
      showMessage(res.message || '跟进单提交失败', 'err')
    } else {
      showMessage(res.message || '跟进单已提交', 'ok')
      highlightId.value = res.ticket?.id ?? null
      await refreshAll()
    }
  } catch (error) {
    showMessage(error instanceof Error ? error.message : '跟进单提交失败', 'err')
  } finally {
    busy.value = ''
  }
}

function focusTicket(id: number) {
  highlightId.value = id
  document.getElementById(`ticket-card-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

async function doAction(ticket: any, action: string, extra: Record<string, string> = {}) {
  busy.value = `t-${ticket.id}`
  try {
    const res = await followupAction(ticket.id, action, extra)
    if (!res.ok) {
      showMessage(res.detail || res.message || `动作「${action}」失败`, 'err')
    } else {
      showMessage(res.message || `动作「${action}」完成`, 'ok')
      await refreshAll()
    }
  } catch (error) {
    showMessage(error instanceof Error ? error.message : '动作失败', 'err')
  } finally {
    busy.value = ''
  }
}

function openReport(ticket: any) {
  reportOpenId.value = ticket.id
  reportMsg.value = ''
  reportForm.value = {
    发生海域: `${ticket.station}监测海域`,
    优势藻种: '中肋骨条藻',
    藻密度: '1200cells/mL',
    影响面积: '6km²',
    持续天数: '1',
    发现日期: '2026-12-03',
    备注说明: `引用赤潮跟进单 ${ticket.ticket_no} 办理上报`,
  }
}

async function submitReport(ticket: any) {
  busy.value = `report-${ticket.id}`
  reportMsg.value = ''
  try {
    const res = await reportFromFollowup(ticket.id, { ...reportForm.value })
    if (!res.ok) {
      reportKind.value = 'err'
      reportMsg.value = res.detail || res.message || '上报被拒绝'
      return
    }
    reportKind.value = 'ok'
    reportMsg.value = res.message || '上报完成'
    reportOpenId.value = null
    showMessage(res.message || '已完成引用上报', 'ok')
    await refreshAll()
  } catch (error) {
    reportKind.value = 'err'
    reportMsg.value = error instanceof Error ? error.message : '上报失败'
  } finally {
    busy.value = ''
  }
}

onMounted(refreshAll)
</script>

<style scoped>
.followup-panel {
  background: linear-gradient(135deg, #f3f9ff 0%, #eef6fb 100%);
  border: 1px solid #bdd7ee;
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
}
.panel-hint {
  margin: 0 0 12px;
  font-size: 12px;
  color: #5d6d7e;
  line-height: 1.6;
}
.fu-toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
  margin-bottom: 14px;
}
.fu-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #34495e;
}
.fu-field.narrow { width: 130px; }
.fu-field input {
  border: 1px solid #c5d3e0;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 13px;
  min-width: 180px;
}
.fu-field.narrow input { min-width: 0; }
.fu-message {
  font-size: 12px;
  padding: 6px 10px;
  border-radius: 4px;
  max-width: 420px;
}
.fu-message.ok { background: #e8f8f0; color: #1e8449; border: 1px solid #abebc6; }
.fu-message.err { background: #fde8e8; color: #c0392b; border: 1px solid #f5b7b1; }
.fu-section-title {
  font-size: 13px;
  font-weight: 700;
  color: #1a5276;
  margin: 14px 0 8px;
  padding-left: 8px;
  border-left: 3px solid #3498db;
}
.group-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  gap: 10px;
}
.group-card {
  background: #fff;
  border-radius: 6px;
  padding: 12px;
  border-left: 4px solid #95a5a6;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}
.group-card.hit { border-left-color: #e74c3c; }
.group-card.below { border-left-color: #27ae60; }
.group-card.supplement { border-left-color: #f39c12; }
.group-head { display: flex; justify-content: space-between; align-items: center; }
.group-head strong { font-size: 14px; color: #1b2631; }
.verdict-badge, .ticket-status {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 10px;
  white-space: nowrap;
}
.badge-hit { background: #fde8e8; color: #c0392b; }
.badge-below { background: #e8f8f0; color: #1e8449; }
.badge-supplement { background: #fef5e7; color: #b9770e; }
.st-ok { background: #e8f4fd; color: #21618c; }
.st-warn { background: #fef5e7; color: #b9770e; }
.st-err { background: #fde8e8; color: #c0392b; }
.st-muted { background: #f0f0f0; color: #7f8c8d; }
.group-meta { color: #7f8c8d; font-size: 11px; }
.pair-values { display: flex; flex-wrap: wrap; gap: 6px 14px; color: #34495e; }
.pair-values b { color: #1a5276; font-size: 13px; }
.pair-values .ratio b { font-size: 15px; }
.group-reason { color: #5d6d7e; line-height: 1.5; }
.correction-note { color: #b9770e; font-size: 11px; }
.group-ticket { font-size: 11px; color: #5d6d7e; display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.group-actions { margin-top: 2px; }
.btn.small { padding: 4px 10px; font-size: 12px; }
.muted { color: #95a5a6; font-size: 11px; }
.empty-state { color: #95a5a6; font-size: 12px; padding: 14px; text-align: center; background: #fff; border-radius: 6px; }
.ticket-list { display: flex; flex-direction: column; gap: 10px; }
.ticket-card {
  background: #fff;
  border: 1px solid #d6e4f0;
  border-radius: 6px;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ticket-card.highlighted { box-shadow: 0 0 0 2px #3498db; }
.ticket-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.ticket-head strong { color: #1a5276; font-size: 14px; margin-right: 10px; }
.ticket-scope { font-size: 12px; color: #5d6d7e; }
.ticket-criteria {
  display: grid;
  grid-template-columns: 1fr 24px 1fr;
  gap: 8px;
  align-items: stretch;
  background: #f8fbfd;
  border-radius: 5px;
  padding: 8px 10px;
}
.crit-col { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: #34495e; }
.crit-label { font-size: 11px; font-weight: 700; color: #7f8c8d; }
.crit-assay { font-size: 11px; color: #7f8c8d; }
.crit-arrow { display: flex; align-items: center; justify-content: center; color: #3498db; font-weight: 700; }
.hit-text { color: #c0392b; font-style: normal; font-weight: 700; }
.below-text { color: #1e8449; font-style: normal; font-weight: 700; }
.missing-text { color: #b9770e; font-weight: 700; }
.review-box { font-size: 12px; color: #34495e; background: #f4f9ff; border-radius: 5px; padding: 6px 10px; }
.scope-text { color: #5d6d7e; }
.report-link-box { font-size: 12px; color: #1e8449; display: flex; flex-direction: column; gap: 2px; }
.check-ok { font-size: 11px; }
.ticket-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.report-form {
  border: 1px dashed #3498db;
  border-radius: 6px;
  padding: 12px;
  background: #f7fbff;
}
.report-form h4 { margin: 0 0 10px; font-size: 13px; color: #1a5276; }
.report-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 8px 12px;
  margin-bottom: 10px;
}
.report-grid label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: #34495e; }
.report-grid label.wide { grid-column: 1 / -1; }
.report-grid input {
  border: 1px solid #c5d3e0;
  border-radius: 4px;
  padding: 6px 8px;
  font-size: 13px;
}
.page-actions { display: flex; gap: 8px; justify-content: flex-end; }
.link {
  background: none;
  border: none;
  color: #2980b9;
  cursor: pointer;
  font-size: 12px;
  padding: 0;
  text-decoration: underline;
}
</style>
