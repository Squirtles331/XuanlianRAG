<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { useAdmin } from '@/stores/admin'
import OptionFields from './OptionFields.vue'
import { availableGroups, draftAccess, grantedAccess, scopeLabels } from '../access'
import {
  assignable, checkIdentity, checkInitialOptions, checkSort, draft, flatten, keyHint, labels, maxOptions, newOption,
  payload, targets, tree, userHint,
  type Directory, type Entry, type Section,
} from './model'

defineOptions({ name: 'OrgEditor' })
const props = defineProps<{ section: Section; record?: Entry; parent?: string; readonly?: boolean }>()
const emit = defineEmits<{ close: []; saved: [id: string] }>()
const admin = useAdmin()
const source = computed(() => admin.view as typeof admin.view & Directory)
const revision = admin.view.revision
const entry = reactive(draft(props.record))
const access = reactive(draftAccess(props.section === 'roles' && props.record && Object.hasOwn(admin.view.roleAccess, props.record.id)
  ? admin.view.roleAccess[props.record.id] : undefined))
const operationGroups = computed(() => availableGroups(source.value.menus, entry))
const departmentChoices = computed(() => flatten(tree(source.value.departments)))
if (!props.record && props.parent) {
  if (props.section === 'users') entry.departmentId = props.parent
  else entry.parentId = props.parent
}
const title = labels[props.section]
const isMenu = props.section === 'menus'
const error = ref('')
const folded = ref(new Set<string>())
const nodes = computed(() => flatten(tree(source.value.menus), folded.value))
const members = computed(() => source.value.users.filter(member => member.roleIds.includes(entry.id)))
function fold(id: string) {
  if (folded.value.has(id)) folded.value.delete(id)
  else folded.value.add(id)
}
const stale = computed(() => admin.stale || revision !== admin.view.revision)
const parents = computed(() => {
  const list = isMenu ? source.value.menus : source.value.departments
  return flatten(tree(list, props.section === 'users' ? undefined : props.record?.id))
    .filter(item => !item.target && (props.section === 'users' || item.depth < 11))
})
const lockedTarget = computed(() => !!props.record && source.value.roles.some(role => role.menuIds.includes(entry.id)))
const hasChildren = computed(() => !!props.record && source.value.menus.some(menu => menu.parentId === entry.id))
function toggle(ids: string[], id: string, checked: boolean) {
  const index = ids.indexOf(id)
  if (checked && index < 0) ids.push(id)
  if (!checked && index >= 0) ids.splice(index, 1)
}
function toggleRead(id: string, checked: boolean) {
  toggle(entry.menuIds, id, checked)
  if (!checked) toggle(entry.writeMenuIds, id, false)
}
async function save() {
  if (props.readonly || admin.busy || stale.value || !admin.canEdit(props.section)) return
  if (props.section === 'dictionaries' && !admin.view.actions.includes(props.record ? 'dictionaries.edit' : 'dictionaries.create')) return
  error.value = checkIdentity(props.section, entry)
  if (!error.value && !props.record && source.value[props.section].some(item => item.id === entry.id)) {
    error.value = title + '标识已存在，请更换。'
  }
  if ((isMenu || props.section === 'departments') && !checkSort(entry.sort)) error.value = '排序须为 0 到 9999 的整数。'
  if (!error.value && props.section === 'dictionaries' && !props.record) error.value = checkInitialOptions(entry.items)
  if (!error.value && props.section === 'roles' && access.scope === 'CUSTOM' && !access.departments.length) {
    error.value = '请至少选择一个授权部门。'
  }
  if (error.value) return
  const path = '/' + props.section + (props.record ? '/' + encodeURIComponent(entry.id) : '')
  const body = payload(props.section, entry, source.value.menus)
  const value = props.section === 'roles' ? { ...body, access: grantedAccess(access, operationGroups.value) } : body
  const ok = await admin.write(path, props.record ? 'PUT' : 'POST', value, title + '已保存')
  if (ok) emit('saved', entry.id)
}
</script>

<template>
  <a-drawer :visible="true" :title="readonly ? title + '详情' : (record ? '编辑' : '新增') + title"
    width="min(540px, 100vw)" :mask-closable="false" :closable="!admin.busy" @cancel="emit('close')">
    <a-form :model="entry" layout="vertical" :disabled="readonly || admin.busy || stale" @submit-success="save">
      <a-form-item :label="title + '标识'" required :extra="record ? '' : (section === 'users' ? userHint : keyHint)">
        <a-input v-model="entry.id" :disabled="!!record" :max-length="section === 'users' ? 36 : 32" :placeholder="section === 'users' ? '填写登记的用户 UUID' : '填写唯一标识'" />
      </a-form-item>
      <a-form-item :label="section === 'users' ? '用户姓名' : title + '名称'" required>
        <a-input v-model="entry.name" :max-length="48" show-word-limit placeholder="请输入名称" />
      </a-form-item>
      <template v-if="section === 'users'">
        <a-form-item v-if="record && admin.view.admin" label="登录账号" extra="保存用户后，在用户列表点击「重置密码」可设置账号及临时密码。">
          {{ admin.view.usernames[record.id] || '尚未设置' }}
        </a-form-item>
        <a-form-item label="所属部门">
          <a-select v-model="entry.departmentId" allow-search>
            <a-option value="">未分配</a-option>
            <a-option v-for="item in parents" :key="item.id" :value="item.id">{{ item.path }} · {{ item.id }}</a-option>
          </a-select>
        </a-form-item>
        <a-form-item label="分配角色">
          <a-select v-model="entry.roleIds" multiple allow-search allow-clear placeholder="选择一个或多个角色">
            <a-option v-for="item in source.roles" :key="item.id" :value="item.id">{{ item.name }}{{ item.enabled ? '' : '（已停用）' }}</a-option>
          </a-select>
        </a-form-item>
      </template>
      <template v-if="section === 'departments' || isMenu">
        <a-form-item :label="isMenu ? '上级目录' : '上级部门'">
          <a-select v-model="entry.parentId" allow-search>
            <a-option value="">顶级{{ title }}</a-option>
            <a-option v-for="item in parents" :key="item.id" :value="item.id">{{ item.path }}</a-option>
          </a-select>
        </a-form-item>
        <a-form-item v-if="isMenu" label="关联页面" :extra="lockedTarget ? '更换页面前，请先解除角色授权。' : hasChildren ? '包含子菜单的目录不能改为页面。' : ''">
          <a-select v-model="entry.target" :disabled="lockedTarget || hasChildren || readonly">
            <a-option value="">目录</a-option>
            <a-option v-for="(caption, id) in targets" :key="id" :value="id">{{ caption }}</a-option>
          </a-select>
        </a-form-item>
        <a-form-item label="排序" required>
          <a-input-number v-model="entry.sort" mode="button" :min="0" :max="9999" :precision="0" />
        </a-form-item>
      </template>
      <a-form-item label="状态">
        <a-radio-group v-model="entry.enabled">
          <a-radio :value="true">启用</a-radio>
          <a-radio :value="false">停用</a-radio>
        </a-radio-group>
      </a-form-item>
      <template v-if="section === 'dictionaries' && !record">
        <a-divider orientation="left">初始字典项（可选）</a-divider>
        <p class="muted">字典和选项一起保存，最多 {{ maxOptions }} 项。保存后需要编辑字典权限才能调整选项。</p>
        <article v-for="(_, index) in entry.items" :key="index" class="initial-item">
          <div class="toolbar">
            <strong>第 {{ index + 1 }} 项</strong><span class="spacer" />
            <a-link status="danger" :disabled="readonly || stale || admin.busy" @click="entry.items.splice(index, 1)">移除选项</a-link>
          </div>
          <OptionFields v-model="entry.items[index]" />
        </article>
        <a-button :disabled="readonly || stale || admin.busy || entry.items.length >= maxOptions"
          @click="entry.items.push(newOption(entry.items.length))">
          <template #icon><icon-plus /></template>添加选项
        </a-button>
      </template>
      <template v-if="section === 'roles'">
        <a-divider orientation="left">菜单权限</a-divider>
        <div v-if="source.menus.some(menu => menu.target)" class="permissions">
          <div v-for="menu in nodes" :key="menu.id" class="permission" :style="{ paddingLeft: (10 + menu.depth * 12) + 'px' }">
            <button v-if="!menu.target" type="button" :disabled="!menu.children.length"
              :aria-expanded="!folded.has(menu.id)" @click="fold(menu.id)">
              <icon-right v-if="folded.has(menu.id)" /><icon-down v-else />
              <icon-folder /> {{ menu.title }}
            </button>
            <template v-else>
              <a-checkbox :model-value="entry.menuIds.includes(menu.id)" :disabled="readonly || stale || admin.busy"
                @change="toggleRead(menu.id, $event === true)">{{ menu.title }}</a-checkbox>
              <a-checkbox v-if="assignable(menu)" :model-value="entry.writeMenuIds.includes(menu.id)"
                :disabled="readonly || stale || admin.busy || !entry.menuIds.includes(menu.id)"
                @change="toggle(entry.writeMenuIds, menu.id, $event === true)">允许编辑</a-checkbox>
            </template>
          </div>
        </div>
        <a-empty v-else description="请先在菜单管理中添加页面" />
        <p class="muted">勾选页面授予查看权限。字典和系统配置可单独授权编辑。</p>
        <template v-if="admin.view.admin">
          <a-divider orientation="left">数据权限</a-divider>
          <a-form-item label="数据范围" extra="仅限制该角色可查看的用户和部门。自定义部门不自动包含下级。">
            <a-select v-model="access.scope">
              <a-option v-for="(label, key) in scopeLabels" :key="key" :value="key">{{ label }}</a-option>
            </a-select>
          </a-form-item>
          <a-form-item v-if="access.scope === 'CUSTOM'" label="授权部门" required>
            <a-select v-model="access.departments" multiple allow-search allow-clear
              :placeholder="departmentChoices.length ? '选择一个或多个部门' : '请先在部门管理中创建部门'">
              <a-option v-for="item in departmentChoices" :key="item.id" :value="item.id">{{ item.path }} · {{ item.id }}</a-option>
            </a-select>
          </a-form-item>
          <template v-if="operationGroups.length">
            <a-divider orientation="left">按钮权限</a-divider>
            <a-form-item v-for="group in operationGroups" :key="group.target" :label="group.label">
              <a-space wrap>
                <a-checkbox v-for="[id, label] in group.items" :key="id" :model-value="access.actions.includes(id)"
                  :disabled="readonly || stale || admin.busy" @change="toggle(access.actions, id, $event === true)">{{ label }}</a-checkbox>
              </a-space>
            </a-form-item>
          </template>
        </template>
        <template v-if="record && admin.view.admin">
          <a-divider orientation="left">角色成员（{{ members.length }}）</a-divider>
          <a-space wrap>
            <a-tag v-for="member in members" :key="member.id" :title="member.id">{{ member.name }}</a-tag>
          </a-space>
        </template>
      </template>
    </a-form>
    <a-alert v-if="stale" type="warning">数据已变化，请关闭并刷新后重试。</a-alert>
    <a-alert v-else-if="error" type="error">{{ error }}</a-alert>
    <template #footer>
      <a-space>
        <a-button :disabled="admin.busy" @click="emit('close')">{{ readonly ? '关闭' : '取消' }}</a-button>
        <a-button v-if="!readonly" :loading="admin.busy" :disabled="stale" type="primary" @click="save">保存</a-button>
      </a-space>
    </template>
  </a-drawer>
</template>

<style scoped>
.initial-item { margin-bottom: 14px; padding: 12px 12px 0; border: 1px solid var(--color-border-2); border-radius: 5px; }
.initial-item .toolbar { margin-bottom: 12px; }
.permissions { border: 1px solid var(--color-border-2); border-radius: 4px; }
.permission { display: flex; gap: 10px; align-items: center; justify-content: space-between; padding: 10px; overflow-wrap: anywhere; }
.permission + .permission { border-top: 1px solid var(--color-border-1); }
.permission > button { color: var(--color-text-2); font: inherit; background: none; border: none; cursor: pointer; text-align: left; }
.permission > :last-child:not(:only-child) { flex: none; }
</style>
