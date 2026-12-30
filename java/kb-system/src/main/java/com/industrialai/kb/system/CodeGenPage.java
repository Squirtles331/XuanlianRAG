package com.industrialai.kb.system;

import java.util.List;
import java.util.stream.Collectors;

import com.industrialai.kb.system.CodeGenerator.Column;
import com.industrialai.kb.system.CodeGenerator.Plan;

/** Vue 页只使用已校验的列、属性和表标识。输入值作为数据交给同目录的类型化客户端。 */
final class CodeGenPage {
    private CodeGenPage() {
    }

    private static String binding(Column field) {
        String read = "value('" + field.property() + "')";
        String converted = switch (field.type()) {
            case INTEGER -> "Number(" + read + ")";
            case BOOLEAN -> read + " === 'true'";
            default -> read;
        };
        return "    " + field.property() + ": "
                + (field.nullable() ? "nulls." + field.property() + " ? null : " : "") + converted + ",";
    }

    static String render(Plan plan, List<Column> fields) {
        String definitions = fields.stream().map(field -> "  { key: '" + field.property() + "', label: '"
                + field.name() + "', type: '" + field.type() + "', nullable: " + field.nullable() + " },")
                .collect(Collectors.joining("\n"));
        return PAGE.replace("@TABLE@", plan.table()).replace("@ENTITY@", plan.className())
                .replace("@FIELDS@", definitions)
                .replace("@BINDINGS@", fields.stream().map(CodeGenPage::binding).collect(Collectors.joining("\n")));
    }

    private static final String PAGE = """
            <script setup lang="ts">
            import { onMounted, reactive, ref } from 'vue'
            import { client, type Input, type Row } from './@TABLE@'

            const props = defineProps<{ request: typeof fetch }>()
            const api = client((url, init) => props.request(url, init))
            const fields: { key: keyof Input; label: string; type: string; nullable: boolean }[] = [
            @FIELDS@
            ]
            const rows = ref<Row[]>([])
            const cursors = ref(['0'])
            const more = ref(false)
            const busy = ref(false)
            const message = ref('')
            const error = ref('')
            const editing = ref(false)
            const editingId = ref('')
            const draft = reactive<Partial<Record<keyof Input, string>>>({})
            const nulls = reactive<Partial<Record<keyof Input, boolean>>>({})

            async function run(work: () => Promise<void>) {
              if (busy.value) return
              busy.value = true
              error.value = message.value = ''
              try {
                await work()
              } catch {
                error.value = message.value ? '列表刷新失败，请重新读取。' : '请求失败，请检查权限和数据，刷新核对后再试。'
              } finally {
                busy.value = false
              }
            }

            async function load(history: string[]) {
              const page = await api.list(history[history.length - 1] ?? '0', 11)
              rows.value = page.slice(0, 10)
              more.value = page.length > 10
              cursors.value = history
            }

            function next() {
              const last = rows.value[rows.value.length - 1]
              if (last && more.value) void run(() => load([...cursors.value, last.id]))
            }

            function open(row?: Row) {
              for (const field of fields) {
                const raw = row?.[field.key]
                nulls[field.key] = field.nullable && raw == null
                draft[field.key] = raw == null ? (field.type === 'BOOLEAN' ? 'false' : '') : String(raw)
              }
              editingId.value = row?.id ?? ''
              editing.value = true
              message.value = error.value = ''
            }

            // BIGINT、DECIMAL 以十进制字符串往返，避免经过 JavaScript 浮点数。
            function value(key: keyof Input): string {
              const text = draft[key] ?? ''
              const type = fields.find(field => field.key === key)?.type
              if (type === 'INTEGER' || type === 'BIGINT') {
                if (!/^-?\\d{1,19}$/.test(text)) throw new Error()
                const n = BigInt(text)
                const bits = type === 'INTEGER' ? 32 : 64
                if (BigInt.asIntN(bits, n) !== n) throw new Error()
              }
              if (type === 'DECIMAL' && !/^-?\\d{1,14}(\\.\\d{1,4})?$/.test(text)) throw new Error()
              if (type === 'TIMESTAMP' && !/^\\d{4}-\\d\\d-\\d\\dT\\d\\d:\\d\\d(:\\d\\d(\\.\\d{1,6})?)?$/.test(text)) throw new Error()
              return text
            }

            function input(): Input {
              return {
            @BINDINGS@
              }
            }

            function save() {
              let data: Input
              try {
                data = input()
              } catch {
                error.value = '请核对整数范围、小数精度与日期时间格式。'
                return
              }
              void run(async () => {
                const id = editingId.value
                const result = id ? await api.update(id, data) : await api.create(data)
                editing.value = false
                message.value = '已保存，主键 ' + result.id
                await load(cursors.value)
              })
            }

            function remove(id: string) {
              if (!window.confirm('确定删除主键为 ' + id + ' 的记录？此操作无法撤销。')) return
              void run(async () => {
                await api.remove(id)
                message.value = '已删除记录。'
                const back = rows.value.length === 1 && cursors.value.length > 1
                await load(back ? cursors.value.slice(0, -1) : cursors.value)
              })
            }

            onMounted(() => run(() => load(['0'])))
            </script>

            <template>
              <section class="crud" :aria-busy="busy">
                <header>
                  <h2>@ENTITY@</h2>
                  <button :disabled="busy || editing" @click="open()">新增</button>
                  <button :disabled="busy || editing" @click="run(() => load(cursors))">刷新</button>
                </header>
                <p role="status">{{ busy ? '正在加载…' : message }}</p>
                <p v-if="error" role="alert">{{ error }}</p>
                <form v-if="editing" autocomplete="off" @submit.prevent="save">
                  <fieldset :disabled="busy">
                    <legend>{{ editingId ? '编辑记录 ' + editingId : '新增记录' }}</legend>
                    <div v-for="field in fields" :key="field.key" class="field">
                      <label>
                        {{ field.label }} · {{ field.type }}
                        <select v-if="field.type === 'BOOLEAN'" v-model="draft[field.key]" :disabled="nulls[field.key]">
                          <option value="true">是</option><option value="false">否</option>
                        </select>
                        <textarea v-else-if="field.type === 'TEXT'" v-model="draft[field.key]" :disabled="nulls[field.key]" />
                        <input v-else v-model="draft[field.key]" :disabled="nulls[field.key]"
                          :required="field.type !== 'VARCHAR'"
                          :placeholder="field.type === 'TIMESTAMP' ? '2026-01-01T12:00:00' : field.type === 'DECIMAL' ? '最多 14 位整数和 4 位小数' : ''" />
                      </label>
                      <label v-if="field.nullable"><input v-model="nulls[field.key]" type="checkbox" /> 空值</label>
                    </div>
                    <button type="submit">保存</button>
                    <button type="button" @click="editing = false; error = ''">取消</button>
                  </fieldset>
                </form>
                <template v-else>
                  <div class="scroll">
                    <table>
                      <thead><tr><th>id</th><th v-for="f in fields" :key="f.key">{{ f.label }}</th><th>操作</th></tr></thead>
                      <tbody>
                        <tr v-for="row in rows" :key="row.id">
                          <td>{{ row.id }}</td>
                          <td v-for="f in fields" :key="f.key">{{ row[f.key] ?? '—' }}</td>
                          <td>
                            <button :disabled="busy" @click="run(async () => open(await api.get(row.id)))">编辑</button>
                            <button :disabled="busy" @click="remove(row.id)">删除</button>
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <p v-if="!rows.length && !busy && !error">暂无记录</p>
                  <footer>
                    <button :disabled="busy || cursors.length === 1" @click="run(() => load(cursors.slice(0, -1)))">上一页</button>
                    <span>第 {{ cursors.length }} 页</span>
                    <button :disabled="busy || !more" @click="next">下一页</button>
                  </footer>
                </template>
              </section>
            </template>

            <style scoped>
            .crud { min-width: 0; color: #1b2a43; background: white; padding: 1rem; border-radius: 12px }
            header, footer, .field { display: flex; flex-wrap: wrap; align-items: center; gap: 12px }
            h2 { margin: 0 auto 0 0 }
            .scroll { overflow: auto }
            table { border-collapse: collapse; width: 100% }
            td, th { padding: 12px; border-bottom: 1px solid #dce4ef; text-align: left; max-width: 32rem; overflow-wrap: anywhere }
            th { background: #f4f7fb }
            button, textarea, input, select { color: inherit; font: inherit; padding: 7px; border: 1px solid #c6d2e2; border-radius: 6px }
            button { cursor: pointer; background: white; color: #1553be; white-space: nowrap }
            button:disabled { opacity: .55; cursor: default }
            button + button { margin-left: 6px }
            fieldset { min-width: 0; border: 1px solid #dce4ef }
            .field { margin: 12px 0 }
            .field label:first-child { display: grid; flex: 1 1 240px; gap: 4px; min-width: 0 }
            .field label:first-child > * { min-width: 0 }
            [role=alert] { color: #a71927 }
            footer { justify-content: flex-end; margin-top: 16px }
            </style>
            """;
}
