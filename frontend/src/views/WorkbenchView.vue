<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>
            {{ row.status }}
            <span v-if="meta.key === 'shelter'" class="protocol-chip" :data-testid="`protocol-${row.id}`">
              {{ row.status_code ?? '—' }} / {{ row['协议核验状态'] ?? '未迁移' }}
            </span>
          </td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="handleAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <!-- 避难场所：状态协议迁移与核验 -->
    <section v-if="meta.key === 'shelter'" class="protocol-panel" data-testid="protocol-panel">
      <div class="protocol-head">
        <div>
          <h3>状态协议迁移</h3>
          <p class="page-desc">
            旧筛选按中文「场所状态」走，换码不动它；新协议码只做派生。
            重复记录只记一次，识别不了或相互矛盾的保留原文待补核。
          </p>
        </div>
        <div class="page-actions">
          <button class="btn" data-testid="protocol-migrate" type="button" @click="runMigration">
            迁移到新协议
          </button>
          <button class="btn ghost" data-testid="protocol-refresh" type="button" @click="loadProtocol">
            刷新核验结论
          </button>
        </div>
      </div>
      <p v-if="protocol" class="protocol-summary" data-testid="protocol-summary">
        协议 {{ protocol.current }}（旧 {{ protocol.legacy }}） · 场所 {{ protocol.shelters }} ·
        已核验 {{ protocol.verified }} · 待核/矛盾 {{ protocol.unverified }}
      </p>
      <p v-if="migrationNote" class="protocol-note" data-testid="protocol-note">{{ migrationNote }}</p>
      <table class="data-table">
        <thead>
          <tr><th>场所</th><th>旧中文状态</th><th>新协议码</th><th>核验</th><th>去重条数</th><th></th></tr>
        </thead>
        <tbody>
          <tr v-for="item in protocolItems" :key="item.id" :data-testid="`protocol-row-${item.id}`">
            <td>{{ item.场所名称 }}</td>
            <td>{{ item.场所状态 }}</td>
            <td>{{ item.status_code ?? '—' }}</td>
            <td :class="item.协议核验状态 === '已核验' ? 'ok-text' : 'error-text'">{{ item.协议核验状态 }}</td>
            <td>{{ item.duplicate_records_skipped }}</td>
            <td>
              <button class="link" type="button" :data-testid="`ledger-${item.id}`" @click="openLedger(item.id)">
                查看依据
              </button>
            </td>
          </tr>
        </tbody>
      </table>
    </section>

    <!-- 灾民安置：名额核验联的入场核验 -->
    <section v-if="meta.key === 'affiliate'" class="protocol-panel" data-testid="admission-panel">
      <div class="protocol-head">
        <div>
          <h3>入场核验</h3>
          <p class="page-desc">
            新家庭申请先由名额核验联核对场所实际空床；已入住家庭继续有效，
            未核验的场所不确认空床，登记后同步更新已安置人数。
          </p>
        </div>
      </div>
      <form class="filter-bar" @submit.prevent="submitAdmission">
        <label class="filter-item">
          <span>申请安置点</span>
          <select v-model="admissionPointId" data-testid="admission-shelter">
            <option v-for="item in rows" :key="item.id" :value="item.id">
              {{ item['安置点名称'] }}（{{ item.status }}）
            </option>
          </select>
        </label>
        <label class="filter-item">
          <span>家庭名称</span>
          <input v-model="admission.family_name" data-testid="admission-family" placeholder="如 张家（仓山区）" />
        </label>
        <label class="filter-item">
          <span>人数</span>
          <input v-model.number="admission.people" data-testid="admission-people" type="number" min="1" />
        </label>
        <label class="filter-item">
          <span>核验人员</span>
          <input v-model="admission.operator" data-testid="admission-operator" placeholder="名额核验联值班人" />
        </label>
        <button class="btn primary" data-testid="admission-submit" type="submit">核验并确认空床</button>
      </form>
      <p v-if="admissionResult" class="protocol-note" data-testid="admission-result">{{ admissionResult }}</p>
    </section>


    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
    <div v-if="showLedger" class="modal-backdrop" data-testid="ledger-modal" @click.self="showLedger = false">
      <div class="modal">
        <h3>{{ ledger?.场所.场所名称 }} · 状态依据</h3>
        <p v-if="ledger" class="protocol-note">
          核验：{{ ledger.状态协议.核验 }} · 中文状态：{{ ledger.状态协议.中文状态 ?? '—' }} ·
          协议码：{{ ledger.状态协议.status_code ?? '—' }}
        </p>
        <table v-if="ledger" class="data-table">
          <thead>
            <tr><th>原文 status</th><th>原文场所状态</th><th>来源</th><th>记录时间</th><th>结论</th></tr>
          </thead>
          <tbody>
            <tr v-for="(item, index) in ledger.状态协议.原文" :key="index">
              <td>{{ item.原文.status || '—' }}</td>
              <td>{{ item.原文.场所状态 || '—' }}</td>
              <td>{{ item.来源 }}</td>
              <td>{{ item.记录时间 ?? '—' }}</td>
              <td>{{ item.核验 }}</td>
            </tr>
          </tbody>
        </table>
        <p v-if="ledger" class="protocol-note" data-testid="ledger-basis">{{ ledger.状态协议.依据 }}</p>
        <p v-if="ledger" class="protocol-note" data-testid="ledger-beds">
          容纳 {{ ledger.床位.容纳人数 }} · 已入住 {{ ledger.床位.已入住家庭数 }} 户
          {{ ledger.床位.已入住人数 }} 人 · 轮休/其他占用 {{ ledger.床位.已占用床位数 }} ·
          实际空床 {{ ledger.床位.实际空床 }}
        </p>
        <form
          v-if="ledger && ledger.状态协议.核验 !== '已核验'"
          class="filter-bar"
          @submit.prevent="submitReverify"
        >
          <label class="filter-item">
            <span>补核状态</span>
            <select v-model="reverify.status" data-testid="reverify-status">
              <option v-for="status in meta.statuses" :key="status" :value="status">{{ status }}</option>
            </select>
          </label>
          <label class="filter-item">
            <span>依据</span>
            <input v-model="reverify.basis" data-testid="reverify-basis" placeholder="回原记录的核对说明" />
          </label>
          <label class="filter-item">
            <span>补核人</span>
            <input v-model="reverify.operator" data-testid="reverify-operator" />
          </label>
          <button class="btn primary" data-testid="reverify-submit" type="submit">补核并重新换码</button>
        </form>
        <div class="page-actions">
          <button class="btn" type="button" @click="showLedger = false">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  admitFamily,
  createEntry,
  downloadEntries,
  listEntries,
  loadShelterLedger,
  loadShelterProtocol,
  migrateShelters,
  moduleMeta,
  reverifyShelter,
  runAction as applyAction,
  type ShelterLedger,
  type ShelterProtocolStatus,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
// 旧版入口沿用的就是中文业务状态筛选，这里把状态字段也放进筛选条。
const legacyStatusField = meta.key === 'shelter' ? '场所状态' : meta.key === 'affiliate' ? '安置状态' : ''
const filterFields = [
  ...meta.fields.slice(0, 3),
  ...(legacyStatusField ? [legacyStatusField] : []),
]
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})

// 状态协议与名额核验
const protocol = ref<ShelterProtocolStatus | null>(null)
const migrationNote = ref('')
const protocolItems = ref<Array<{
  id: number
  场所名称: string
  场所状态: string
  status_code: string | null
  协议核验状态: string
  duplicate_records_skipped: number
}>>([])
const showLedger = ref(false)
const ledger = ref<ShelterLedger | null>(null)
const reverify = ref({ status: '已启用', basis: '', operator: '' })
const admissionResult = ref('')
const admissionPointId = ref<number>(0)
const admission = ref({ family_name: '', people: 1, operator: '' })

const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

// 安置点的「确认供给」由名额核验联带新家庭申请一起提交；
// 核验不过就停在原状态，不推进、不占床。
function handleAction(action: string, row: EntryRow) {
  if (meta.key === 'affiliate' && action === '确认供给') {
    const pending = admission.value
    if (pending.family_name.trim() && pending.operator.trim()) {
      void submitAdmissionFor(row)
      return
    }
  }
  void runAction(action, row)
}

async function submitAdmission() {
  const point = rows.value.find((row) => Number(row.id) === Number(admissionPointId.value))
  if (!point) {
    admissionResult.value = '请选择关联安置记录的安置点'
    return
  }
  await submitAdmissionFor(point)
}

async function submitAdmissionFor(row: EntryRow) {
  admissionResult.value = ''
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), '确认供给', {
      applicant: {
        家庭名称: admission.value.family_name,
        人数: admission.value.people,
        来源: '现场登记',
      },
      operator: admission.value.operator,
    })
    admissionResult.value = result.message
    if (!result.ok) throw new Error(result.message)
    await reload()
    await loadProtocol()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '入场核验失败'
  }
}

async function loadProtocol() {
  try {
    protocol.value = await loadShelterProtocol()
    const previous = new Map(
      protocolItems.value.map((item) => [item.id, item.duplicate_records_skipped]),
    )
    protocolItems.value = protocol.value.items.map((item) => ({
      ...item,
      duplicate_records_skipped: previous.get(item.id) ?? 0,
    }))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '协议状态读取失败'
  }
}

async function runMigration() {
  migrationNote.value = ''
  errorMessage.value = ''
  try {
    const result = await migrateShelters()
    migrationNote.value =
      `迁移完成：${result.shelters} 个场所，换码 ${result.changed} 个，` +
      `已核验 ${result.verified}，待核/矛盾 ${result.unverified}，重复记录跳过 ${result.duplicates_skipped} 条`
    protocolItems.value = result.results.map((item) => ({
      id: item.id,
      场所名称: item.场所名称,
      场所状态: '',
      status_code: item.status_code,
      协议核验状态: item.verification,
      duplicate_records_skipped: item.duplicate_records_skipped,
    }))
    await loadProtocol()
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '迁移失败'
  }
}

async function openLedger(id: number) {
  try {
    ledger.value = await loadShelterLedger(id)
    reverify.value = {
      status: ledger.value.状态协议.中文状态 ?? '已启用',
      basis: '',
      operator: '',
    }
    showLedger.value = true
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '依据读取失败'
  }
}

async function submitReverify() {
  if (!ledger.value) return
  errorMessage.value = ''
  try {
    const result = await reverifyShelter(
      Number(ledger.value.场所.id),
      reverify.value.status,
      reverify.value.basis,
      reverify.value.operator,
    )
    if (!result.ok) throw new Error(result.message)
    await openLedger(Number(ledger.value.场所.id))
    await loadProtocol()
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '补核失败'
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
    if (meta.key === 'affiliate' && !rows.value.some((row) => Number(row.id) === Number(admissionPointId.value))) {
      admissionPointId.value = rows.value.length ? Number(rows.value[0].id) : 0
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(async () => {
  await reload()
  if (meta.key === 'shelter' || meta.key === 'affiliate') {
    await loadProtocol()
  }
})
</script>
