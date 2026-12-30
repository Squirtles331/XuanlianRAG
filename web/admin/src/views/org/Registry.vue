<script setup lang="ts">
import { computed, ref } from 'vue'
import type { TableColumnData } from '@arco-design/web-vue'
import { IconSearch } from '@arco-design/web-vue/es/icon'
import GiCellAvatar from '@/components/GiCell/GiCellAvatar.vue'
import GiCellStatus from '@/components/GiCell/GiCellStatus.vue'
import GiCellTags from '@/components/GiCell/GiCellTags.vue'
import { GiForm, type ColumnItem } from '@/components/GiForm'
import GiPageLayout from '@/components/GiPageLayout/index.vue'
import { useAdmin } from '@/stores/admin'
import PasswordDialog from '@/components/PasswordDialog.vue'
import { scopeLabels } from '../access'
import Editor from './Editor.vue'
import Batch from './Batch.vue'
import { filterTree, flatten, labels, targets, tree, type Entry, type Directory } from './model'

defineOptions({ name: 'OrgRegistry' })
const props = defineProps<{ section: 'users' | 'roles' | 'departments' | 'menus'; source: Directory }>()
const admin = useAdmin()
const section = props.section
const users = section === 'users'
const hasDeptPane = computed(() => users && (admin.view.admin || props.source.departments.length > 0))
const roles = section === 'roles'
const hierarchy = section === 'departments' || section === 'menus'
const title = labels[section]
const writable = computed(() => admin.canEdit(section))
const disabled = computed(() => admin.busy || admin.stale)
const editor = ref<{ record?: Entry; parent?: string; readonly?: boolean }>()
const batch = ref<{ action: 'import' | 'export' | 'grant'; roleId?: string }>()
const deleting = ref<Entry>()
const resetting = ref<Entry>()
const filters = ref({ keyword: '', status: '' })
const placeholder = '搜索' + title + '名称或标识'
const queryColumns: ColumnItem<typeof filters.value>[] = [
  {
    field: 'keyword', label: placeholder, type: 'input', span: { xs: 24, sm: 11 },
    props: { placeholder }, slots: { prefix: IconSearch },
  },
  {
    field: 'status', label: '筛选状态', type: 'select', span: { xs: 12, sm: 6 },
    props: {
      allowClear: false, placeholder: '全部状态',
      options: [{ value: '', label: '全部状态' }, { value: 'true', label: '已启用' }, { value: 'false', label: '已停用' }],
    },
  },
]
const department = ref('')
const searchDept = ref('')
const folded = ref(new Set<string>())
const deptTree = computed(() => tree(props.source.departments))
const filteredDepts = computed(() => filterTree(deptTree.value, searchDept.value))
const branchTree = computed(() => tree(section === 'menus' ? props.source.menus : props.source.departments))
const allBranches = computed(() => flatten(branchTree.value))
const filtering = computed(() => !!filters.value.keyword.trim() || !!filters.value.status)
const canFold = computed(() => allBranches.value.some(item => item.children.length))
const allRows = computed(() => {
  const { users: members, roles: permissions, menus } = props.source
  const lookup = (rows: Entry[], id: string) => rows.find(item => item.id === id)?.name || id
  if (users) {
    const dept = flatten(deptTree.value).find(row => row.id === department.value)
    const scope = dept ? new Set(flatten([dept]).map(row => row.id)) : undefined
    return members.filter(member => !scope || scope.has(member.departmentId)).map(member => ({
      ...member,
      username: admin.view.admin ? admin.view.usernames[member.id] ?? '' : '',
      department: lookup(props.source.departments, member.departmentId) || '未分配',
      tags: member.roleIds.map(id => lookup(permissions, id)),
    }))
  }
  if (roles) {
    return permissions.map(role => ({
      ...role, tags: role.menuIds.map(id => lookup(menus, id)),
      editTags: role.writeMenuIds.map(id => lookup(menus, id)),
      scope: admin.view.admin ? scopeLabels[admin.view.roleAccess[role.id]?.scope || 'ALL'] : '',
      members: props.source.users.filter(user => user.roleIds.includes(role.id)).length,
    }))
  }
  const list = filtering.value ? allBranches.value : flatten(branchTree.value, folded.value)
  return list.map(item => ({
    id: item.id, name: item.name, sort: item.sort, enabled: item.enabled, depth: item.depth,
    expandable: item.children.length > 0, directory: !item.target, targetName: targets[item.target ?? ''] || '目录',
    parent: allBranches.value.find(branch => branch.id === item.parentId)?.name || '顶级' + title,
  }))
})
const filtered = computed(() => {
  const { keyword, status } = filters.value
  const needle = keyword.trim().toLowerCase()
  return allRows.value.filter(row => (!status || String(row.enabled) === status)
    && (!needle || Object.values(row).some(value => typeof value !== 'boolean' && String(value).toLowerCase().includes(needle))))
})
const columns = computed<TableColumnData[]>(() => {
  const details: TableColumnData[] = users
    ? [{ title: '所属部门', dataIndex: 'department', width: 160 },
      ...(admin.view.admin ? [{ title: '登录账号', dataIndex: 'username', width: 160 }] : []),
      { title: '角色', dataIndex: 'tags', slotName: 'tags', width: 220 }]
    : roles
      ? [{ title: '可查看页面', dataIndex: 'tags', slotName: 'tags', width: 260 },
        { title: '可编辑页面', dataIndex: 'editTags', slotName: 'editTags', width: 180 },
        ...(admin.view.admin ? [{ title: '数据范围', dataIndex: 'scope', width: 135 }, { title: '成员数', dataIndex: 'members', width: 92 }] : [])]
      : [{ title: section === 'menus' ? '关联页面' : '上级部门', dataIndex: section === 'menus' ? 'targetName' : 'parent', width: 160 },
        { title: '排序', dataIndex: 'sort', width: 88 }]
  return [
    { title: users ? '用户姓名' : title + '名称', dataIndex: 'name', slotName: 'name', width: hierarchy ? 315 : 230 },
    ...details,
    { title: '状态', dataIndex: 'enabled', slotName: 'state', width: 100 },
    ...(writable.value ? [{ title: '操作', dataIndex: 'actions', slotName: 'actions', width: 192, fixed: 'right' as const }] : []),
  ]
})
function reset() {
  filters.value = { keyword: '', status: '' }
  department.value = searchDept.value = ''
}
function edit(id?: string, readonly = false, parent?: string) {
  const record = props.source[section].find(item => item.id === id)
  if (id && !record) return
  editor.value = { record, readonly, parent: parent || (users && !id ? department.value : '') }
}
function foldAll() {
  folded.value = folded.value.size ? new Set() : new Set(allBranches.value.filter(item => item.children.length).map(item => item.id))
}
function fold(id: string) {
  if (folded.value.has(id)) folded.value.delete(id)
  else folded.value.add(id)
}
function remove(id: string) {
  deleting.value = props.source[section].find(item => item.id === id)
}
async function confirmRemoval() {
  if (!writable.value || disabled.value || !deleting.value) return false
  return admin.write('/' + section + '/' + encodeURIComponent(deleting.value.id), 'DELETE', undefined, title + '已删除')
}
</script>

<template>
  <GiPageLayout :left-width="234" left-label="部门列表">
    <template v-if="hasDeptPane" #left>
      <aside class="panel dept">
        <h3 class="panel-title"><icon-branch /> 部门列表</h3>
        <a-input v-model="searchDept" placeholder="搜索部门" allow-clear>
          <template #prefix><icon-search /></template>
        </a-input>
        <button type="button" class="all-dept" :class="{ active: !department }" @click="department = ''">
          <icon-apps /> 全部部门
        </button>
        <a-tree v-if="filteredDepts.length" :key="searchDept" :data="filteredDepts" block-node default-expand-all
          :selected-keys="department ? [department] : []" @select="department = String($event[0] ?? '')" />
        <a-empty v-else :description="searchDept ? '未找到部门' : '暂无部门，可在部门管理中新增'" />
      </aside>
    </template>
    <section class="panel stack registry">
      <GiForm v-model="filters" class="query" search :columns="queryColumns" :grid-item-props="{ span: { xs: 12, sm: 7 } }" @reset="reset">
        <template v-if="!writable" #suffix>
          <a-space wrap>
            <a-button @click="reset"><template #icon><icon-refresh /></template>重置</a-button>
            <a-tag color="gray">只读</a-tag>
          </a-space>
        </template>
      </GiForm>
      <PanelTable :rows="filtered" :columns="columns">
        <template #toolbar>
          <a-button v-if="writable" type="primary" :disabled="disabled" @click="edit()">
            <template #icon><icon-plus /></template>新增{{ title }}
          </a-button>
          <template v-if="admin.view.admin && writable && (users || section === 'departments')">
            <a-button :disabled="disabled" @click="batch = { action: 'import' }"><template #icon><icon-upload /></template>导入</a-button>
            <a-button :disabled="disabled || !source[section].length" @click="batch = { action: 'export' }">
              <template #icon><icon-download /></template>导出</a-button>
          </template>
          <a-button v-if="roles && admin.view.admin" :disabled="disabled || !source.users.length || !source.roles.length"
            @click="batch = { action: 'grant' }"><template #icon><icon-user-group /></template>批量授权</a-button>
          <a-button v-if="hierarchy && canFold" :disabled="filtering" @click="foldAll">
            {{ folded.size ? '全部展开' : '全部收起' }}
          </a-button>
        </template>
        <template #name="{ record }">
          <GiCellAvatar v-if="users" :name="record.name" :identifier="record.id" is-link @click="edit(record.id, true)" />
          <div v-else class="identity" :style="hierarchy && !filtering ? { paddingLeft: (record.depth * 12) + 'px' } : {}">
            <button v-if="hierarchy && record.expandable && !filtering" type="button" class="fold"
              :aria-label="(folded.has(record.id) ? '展开' : '收起') + record.name" @click="fold(record.id)">
              <icon-right v-if="folded.has(record.id)" /><icon-down v-else />
            </button>
            <div class="caption">
              <button type="button" @click="edit(record.id, true)">{{ record.name }}</button>
              <small class="muted" :title="record.id">{{ record.id }}</small>
            </div>
          </div>
        </template>
        <template #tags="{ record }">
          <GiCellTags v-if="record.tags.length" :data="record.tags" color="arcoblue" />
          <span v-else class="muted">{{ users ? '未分配' : '无' }}</span>
        </template>
        <template #editTags="{ record }">
          <GiCellTags v-if="record.editTags.length" :data="record.editTags" color="green" />
          <span v-else class="muted">无</span>
        </template>
        <template #state="{ record }"><GiCellStatus :status="record.enabled ? 1 : 2" /></template>
        <template #actions="{ record }">
          <a-space>
            <a-link :disabled="disabled" @click="edit(record.id)">编辑</a-link>
            <a-link v-if="users && admin.view.admin" :disabled="disabled" @click="resetting = record">重置密码</a-link>
            <a-link v-if="roles" :disabled="disabled || !source.users.length" @click="batch = { action: 'grant', roleId: record.id }">分配</a-link>
            <a-link v-if="hierarchy && record.directory" :disabled="disabled || record.depth >= 11" @click="edit(undefined, false, record.id)">新增下级</a-link>
            <a-link status="danger" :disabled="disabled" @click="remove(record.id)">删除</a-link>
          </a-space>
        </template>
      </PanelTable>
    </section>
    <PasswordDialog v-if="resetting" :member="resetting" @close="resetting = undefined" />
    <Editor v-if="editor" :section="section" v-bind="editor" @close="editor = undefined" @saved="editor = undefined" />
    <Batch v-if="batch && section !== 'menus'" :section="section" v-bind="batch" @close="batch = undefined" />
    <a-modal v-if="deleting" visible :title="'删除' + title" ok-text="确认删除" :ok-button-props="{ status: 'danger' }"
      :on-before-ok="confirmRemoval" @ok="deleting = undefined" @cancel="deleting = undefined">
      确定删除“{{ deleting.name }}”吗？删除后无法恢复。
      <p v-if="users">登录账号、个人资料、全部私有文件（含回收站）以及消息记录都将一并清除。临时限制访问请改用停用。</p>
    </a-modal>
  </GiPageLayout>
</template>

<style scoped>
.registry, .dept { min-width: 0; }
.dept { max-height: calc(100vh - 150px); overflow: auto; }
.dept .panel-title { margin: 0 0 15px; }
:where(button:not(.arco-btn)) { color: inherit; border: 0; background: transparent; padding: 0; cursor: pointer; font: inherit; }
.all-dept { display: block; margin-top: 12px; width: 100%; padding: 8px; text-align: left; border-radius: 3px; }
.all-dept.active, .all-dept:hover { color: rgb(var(--primary-6)); background: var(--color-primary-light-1); }
.query { max-width: 560px; }
.identity { display: flex; gap: 8px; align-items: center; }
.caption { min-width: 0; }
.caption button { color: rgb(var(--primary-6)); text-align: left; overflow-wrap: anywhere; }
.caption small { display: block; margin-top: 2px; text-overflow: ellipsis; overflow: hidden; white-space: nowrap; }
@media (max-width: 880px) {
  .dept { max-height: 230px; }
}
</style>
