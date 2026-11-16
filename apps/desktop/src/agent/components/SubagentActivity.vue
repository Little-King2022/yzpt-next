<script setup lang="ts">
import type { components } from '../../api/schema'
import { t, type TextKey } from '../../app/i18n'
defineProps<{ run: components['schemas']['AgentRunView']; summary?: string }>()
</script>
<template>
  <details class="subagent-activity">
    <summary>
      <span>{{ t('subtask') }} · {{ run.prompt.slice(0, 40) }}</span
      ><span class="status-tag" :class="run.status">{{ t(run.status as TextKey) }}</span>
    </summary>
    <p>{{ summary || run.message }}</p>
    <div class="mono muted small">{{ run.id }}</div>
  </details>
</template>
<style scoped>
.subagent-activity {
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius);
  padding: 8px 10px;
  margin-bottom: 8px;
}
summary {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  cursor: pointer;
  overflow-wrap: anywhere;
}
p {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
}
</style>
