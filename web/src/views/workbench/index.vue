<script setup lang="ts">
import { computed, defineAsyncComponent, inject } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { entryFor, pageAt } from '@/config/workbench'
import { useDrafts } from '@/stores/modules/drafts'
import { useWorkspace } from '@/stores/modules/workspace'
import KnowledgeStart from './KnowledgeStart.vue'
import DraftForm from './DraftForm.vue'
import ModuleDesk from './ModuleDesk.vue'
import AccountPanel from './AccountPanel.vue'
import CalculationSheet from './CalculationSheet.vue'
import ManuscriptCheck from './ManuscriptCheck.vue'
import AccessReview from './AccessReview.vue'
import OperationsOverview from './OperationsOverview.vue'
import ReleasePreview from './ReleasePreview.vue'
import Documents from './Documents.vue'
import './workbench.css'

defineOptions({ name: 'ProductWorkbench' })
const ChunkPreview = defineAsyncComponent(() => import('./ChunkPreview.vue'))
const MaterialEditor = defineAsyncComponent(() => import('./MaterialEditor.vue'))
const WorkflowEditor = defineAsyncComponent(() => import('./WorkflowEditor.vue'))
const findFeatures = inject<(domain?: string) => void>('findFeatures')!
const drafts = useDrafts()
const workspace = useWorkspace()
const route = useRoute()
const router = useRouter()
const page = computed(() => pageAt.get(route.path)!)
const knowledgeSteps = [
  ['documents/quarantine', '安全扫描'], ['knowledge/proofread', '质量校对'],
  ['knowledge/publish-review', '发布审批'], ['knowledge/index-errors', '重建索引'],
  ['questions/insufficient', '知识问答'], ['questions/sources', '核实来源'],
]
const cards = new Set([
  'home/projects','home/todo','home/links','questions/withdrawn','questions/method','questions/unavailable',
  'documents/revoke','knowledge/rollback','knowledge/rollback-log','diagnostics/submit','templates/resubmit',
  'results/void','tasks/retry','tasks/verify','tasks/receipt','tasks/unsent','tasks/pending','agents/sandbox',
  'workflows/publish','workflows/releases','workflows/rollback','workflows/rollback-log','capabilities/failed',
  'governance/expired','governance/reapply','feedback/tracking',
])
// 以定稿的 2280px 内容区为基准。窄屏由断点改成单列，保留相同的操作顺序。
const inspectorWidths: Record<string,number> = {
  'questions/clarify': 688, 'questions/conversation': 646, 'documents/upload': 646, 'analysis/facts': 646,
  'tasks/run': 646, 'knowledge/share': 755, 'diagnostics/devices': 815, 'planning/roadmap': 662,
  'templates/independent': 634, 'preferences/sources': 758, 'agents/evaluate': 710,
  'capabilities/subscribe': 727, 'governance/export': 780, 'feedback/review': 746,
}
const feature = computed(() => page.value.group + '/' + page.value.slug)
const showSteps = computed(() => knowledgeSteps.some(([key]) => key === feature.value))
const rail = computed(() => inspectorWidths[feature.value])
const modes: Record<string, string> = {
  outline: 'outline', compare: 'compare', read: 'read', preview: 'read', restore: 'recover', merge: 'compare',
}
const editorLinks = [['create', '材料信息'], ['outline', '提纲'], ['editor', '正文'], ['compare', '比较'], ['read', '预览'], ['restore', '恢复']]
const materialTitle = computed(() => drafts.entries['/workspace/writing/create']?.values['标题'])
const related = computed(() => {
  if (page.value.kind === 'home') return { label: '我的待办', path: '/workspace/home/todo' }
  if (page.value.kind === 'graph') return { label: '发布检查', path: '/workspace/workflows/publish' }
  if (page.value.kind === 'material') return { label: '材料编写', path: '/workspace/writing/editor' }
  if (page.value.kind === 'documents') return { label: '资料上传', path: '/workspace/documents/upload' }
  if (page.value.domain === 'B02') return { label: '知识库目录', path: '/spaces' }
  return { label: '返回工作台', path: entryFor('B01') }
})
</script>
<template>
  <div class="workbench" :data-feature="feature"
    :class="{ 'paired-panels': cards.has(feature) || showSteps, 'with-steps': showSteps, 'custom-rail': rail }"
    :style="rail ? { '--rail': rail + 'fr', '--primary': (2280 - rail) + 'fr' } : undefined">
    <header v-if="page.domain !== 'A01'" class="page-heading bench-heading">
      <div>
        <div class="breadcrumb">
          <RouterLink :to="entryFor('B01')">工作台</RouterLink><span>/</span>
          <button class="text-button" @click="findFeatures(page.domain)">{{ page.moduleName }}</button>
        </div>
        <h1>{{ page.title }}</h1>
      </div>
      <nav v-if="page.kind === 'material'" class="bench-actions editor-links" aria-label="材料操作">
        <RouterLink v-for="[slug, label] in editorLinks" :key="slug" :to="'/workspace/writing/' + slug">{{ label }}</RouterLink>
        <RouterLink to="/workspace/templates/submit">送审草稿</RouterLink>
      </nav>
      <div class="bench-actions">
        <button class="text-button" @click="findFeatures(page.domain)">模块功能</button>
        <RouterLink class="button" :to="related.path === page.path ? entryFor(page.domain) : related.path">
          {{ related.path === page.path ? '返回列表' : related.label }}
        </RouterLink>
      </div>
    </header>
    <nav v-if="showSteps && !workspace.accessBlocked" class="knowledge-steps" aria-label="资料处理环节">
      <RouterLink v-for="([key,label],index) in knowledgeSteps" :key="key" :to="'/workspace/' + key">
        <span>{{ index + 1 }}</span>{{ label }}
      </RouterLink>
    </nav>
    <div v-if="workspace.accessBlocked" class="error-panel" role="alert">
      当前授权已失效，页面内容已清空。<button @click="workspace.logout(); router.replace('/login')">重新认证</button>
    </div>
    <AccountPanel v-else-if="page.domain === 'A01' || page.kind === 'session'" :page="page" />
    <KnowledgeStart v-else-if="['home','spaces','ask','settings','history'].includes(page.kind)" :page="page" />
    <AccessReview v-else-if="['home/links','capabilities/failed'].includes(feature)" :page="page" />
    <OperationsOverview v-else-if="page.kind === 'metrics'" :page="page" />
    <CalculationSheet v-else-if="page.kind === 'budget' || page.kind === 'diagnostic'" :page="page" />
    <ManuscriptCheck v-else-if="['templates/independent','templates/resubmit'].includes(feature)" :page="page" />
    <ReleasePreview v-else-if="feature === 'results/authorize'" />
    <ChunkPreview v-else-if="page.kind === 'chunks'" :page="page" />
    <Documents v-else-if="page.kind === 'documents'" :page="page" />
    <WorkflowEditor v-else-if="page.kind === 'graph'" v-model="drafts.workflow" :mode="page.slug" />
    <template v-else-if="page.kind === 'material'">
      <MaterialEditor :slug="page.slug" v-model="drafts.material" :mode="modes[page.slug] || 'edit'" :title="materialTitle" />
    </template>
    <DraftForm v-else-if="page.fields.length" :page="page" />
    <ModuleDesk v-else :page="page" />
  </div>
</template>
<style scoped>
.editor-links{max-width:100%;justify-content:flex-start;gap:10px 24px}
.editor-links a{padding-block:6px;color:var(--muted)}
.editor-links [aria-current],.editor-links a:hover{color:var(--brand);box-shadow:0 2px var(--brand)}
@media(min-width:1800px){.workbench[data-feature="workflows/canvas"]{--head-height:108px}
.workbench[data-feature="workflows/canvas"] .bench-heading{padding-block:10px}
.workbench[data-feature="workflows/canvas"] .breadcrumb{margin-bottom:5px}}
</style>
