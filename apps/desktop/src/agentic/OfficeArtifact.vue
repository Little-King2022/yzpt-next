<script setup lang="ts">
import { computed, ref } from 'vue'
import { homeScope, modelopsScope } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'
import { useWorkbench } from '../stores/workbench'
import { useAgentic } from './workspace'
import AttachmentPreview from './AttachmentPreview.vue'

const props = defineProps<{ artifact: Record<string, unknown>; preview?: boolean }>()
const panel = useAgentic(),
  workbench = useWorkbench()
const busy = ref(false)
const name = computed(
  () =>
    String(props.artifact.name || props.artifact.path_rel || '')
      .split(/[\\/]/)
      .pop() || '',
)
const extension = computed(() => name.value.split('.').pop()?.toUpperCase() || '')
const scope = computed(() => homeScope.runs.has(String(props.artifact.run_id)) ? 'home'
  : modelopsScope.runs.has(String(props.artifact.run_id)) ? 'modelops' : undefined)
const item = computed(() => ({
  id: String(props.artifact.id),
  name: name.value,
  kind: 'other' as const,
  media_type: '',
}))
const size = computed(() => {
  const bytes = Number(props.artifact.size_bytes || 0)
  return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} MB` : `${(bytes / 1024).toFixed(1)} KB`
})
async function act(action: 'open' | 'show' | 'save') {
  if (busy.value) return
  busy.value = true
  try {
    await workbench.perform(() =>
      window.yzpt.shell.artifact(String(props.artifact.id), action, scope.value || ''),
    )
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <article class="office-artifact" :class="extension.toLowerCase()" :data-artifact="artifact.id">
    <button
      class="office-main"
      type="button"
      @click="panel.openPreview({ kind: 'artifact', id: String(artifact.id) })"
    >
      <span class="paper-stack"
        ><span class="paper"
          ><Icon :name="extension === 'XLSX' ? 'table' : 'document'" :size="23" /><i /><i /></span
      ></span>
      <span class="office-info"
        ><strong>{{ name }}</strong
        ><span
          >{{ t(extension === 'XLSX' ? 'officeSpreadsheet' : 'officeDocument') }}<b>·</b
          >{{ extension }}<b>·</b>{{ size }}</span
        ></span
      >
    </button>
    <div class="office-actions">
      <button
        type="button"
        class="office-preview-button"
        @click="panel.openPreview({ kind: 'artifact', id: String(artifact.id) })"
      >
        {{ t('officePreview') }}
      </button>
      <el-dropdown
        trigger="click"
        placement="bottom-end"
        popper-class="office-file-menu"
        @command="act"
      >
        <button type="button" class="office-more" :disabled="busy" :aria-label="t('officeMore')">
          <Icon name="chevron_down" :size="15" />
        </button>
        <template #dropdown
          ><el-dropdown-menu>
            <el-dropdown-item command="open"
              ><Icon name="open" :size="17" />{{ t('officeOpen') }}</el-dropdown-item
            >
            <el-dropdown-item command="show"
              ><Icon name="folder_open" :size="17" />{{ t('officeShow') }}</el-dropdown-item
            >
            <el-dropdown-item command="save" divided
              ><Icon name="save" :size="17" />{{ t('officeSave') }}</el-dropdown-item
            >
          </el-dropdown-menu></template
        >
      </el-dropdown>
    </div>
  </article>
  <AttachmentPreview
    v-if="preview"
    :item="item"
    :content-path="`/api/v1/agent/artifacts/${artifact.id}/content`"
    :scope="scope"
  />
</template>
<style scoped>
:global(.office-file-menu.el-popper) {
  border-radius: 13px;
  box-shadow:
    0 8px 30px #1c30451a,
    0 2px 6px #1c30450a;
}
:global(.office-file-menu .el-dropdown-menu) {
  padding: 6px;
  border-radius: 13px;
}
:global(.office-file-menu .el-dropdown-menu__item) {
  min-width: 220px;
  min-height: 38px;
  gap: 10px;
  padding: 0 12px;
  border-radius: 7px;
  font-size: 13px;
}
.office-artifact {
  --file-color: #4269ba;
  --file-tint: #f1f5ff;
  display: flex;
  align-items: center;
  min-width: 0;
  margin: 12px 0;
  border: 1px solid var(--yz-border);
  border-radius: 16px;
  background: var(--yz-surface, #fff);
  box-shadow:
    0 2px 3px #1c304508,
    0 8px 28px #1c304504;
  transition:
    box-shadow 0.18s,
    border-color 0.18s;
}
.office-artifact:hover {
  border-color: color-mix(in srgb, var(--file-color) 35%, var(--yz-border));
  box-shadow: 0 5px 20px #1c304510;
}
.xlsx {
  --file-color: #228564;
  --file-tint: #eef8f3;
}
.pdf {
  --file-color: #c56a4e;
  --file-tint: #fff4ef;
}
.office-main {
  display: flex;
  align-items: center;
  gap: 20px;
  flex: 1;
  min-width: 0;
  padding: 18px 12px 18px 22px;
  border: 0;
  background: transparent;
  text-align: left;
  color: inherit;
  cursor: pointer;
}
.paper-stack {
  flex: 0 0 48px;
  height: 59px;
  position: relative;
}
.paper-stack::before {
  content: '';
  position: absolute;
  inset: 3px 4px -3px -5px;
  border: 1px solid color-mix(in srgb, var(--file-color) 24%, transparent);
  background: var(--file-tint);
  border-radius: 9px;
  transform: rotate(-7deg);
}
.paper {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 100%;
  border: 1px solid color-mix(in srgb, var(--file-color) 30%, transparent);
  border-radius: 9px;
  background: linear-gradient(160deg, var(--yz-surface, #fff), var(--file-tint));
  color: var(--file-color);
  box-shadow: 0 3px 10px #23405a0a;
}
.paper i {
  width: 20px;
  height: 2px;
  background: currentColor;
  opacity: 0.16;
}
.paper i:last-child {
  width: 14px;
  align-self: flex-start;
  margin-left: 13px;
}
.office-info {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
}
.office-info strong {
  font-size: 14px;
  font-weight: 550;
  line-height: 1.5;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.office-info > span {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--yz-muted);
  font-size: 11px;
  letter-spacing: 0.2px;
}
.office-info b {
  font-weight: 400;
  opacity: 0.5;
}
.office-actions {
  display: flex;
  margin: 0 16px 0 4px;
  border-radius: 9px;
  background: var(--yz-hover, #f1f3f5);
}
.office-actions button {
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
  height: 34px;
}
.office-preview-button {
  padding: 0 12px;
  font-size: 12px;
}
.office-more {
  display: flex;
  align-items: center;
  padding: 0 8px;
  border-left: 1px solid var(--yz-border) !important;
}
.office-actions button:hover {
  background: #71809612;
}
.office-artifact button:focus-visible {
  outline: 2px solid var(--file-color);
  outline-offset: 3px;
  border-radius: 8px;
}
</style>
