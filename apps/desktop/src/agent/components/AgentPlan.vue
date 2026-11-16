<script setup lang="ts">
import { computed } from 'vue'
import { t, type TextKey } from '../../app/i18n'
import Icon from '../../app/Icon.vue'
const props = defineProps<{ plan: Record<string, unknown> }>()
const items = computed(() =>
  Array.isArray(props.plan.items)
    ? props.plan.items.filter(
        (item): item is Record<string, unknown> => !!item && typeof item === 'object',
      )
    : [],
)
const statuses: Record<string, TextKey> = {
  pending: 'queued',
  in_progress: 'running',
  completed: 'completed',
  cancelled: 'cancelled',
  blocked: 'blocked',
}
</script>
<template>
  <details v-if="items.length" class="agent-plan" open>
    <summary>
      <strong><Icon name="task_list_square_ltr" :size="16" />{{ t('plan') }}</strong
      ><span class="muted small">{{ t('version') }} {{ plan.version }}</span>
    </summary>
    <ol>
      <li v-for="(item, index) in items" :key="String(item.id)" :class="String(item.status)">
        <span class="step-marker"
          ><Icon v-if="item.status === 'completed'" name="checkmark" :size="12" /><span v-else>{{
            index + 1
          }}</span></span
        ><span class="step-content">{{
          item.status === 'in_progress' && item.active_form ? item.active_form : item.content
        }}</span
        ><span class="step-state">{{ t(statuses[String(item.status)] || 'queued') }}</span>
      </li>
    </ol>
  </details>
</template>
<style scoped>
.agent-plan {
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  padding: 15px 17px;
  margin: 0 0 24px;
  background: color-mix(in srgb, var(--yz-subtle) 60%, transparent);
}
summary strong {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  font-weight: 500;
}
summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  cursor: pointer;
}
ol {
  list-style: none;
  padding: 0;
  margin: 17px 0 0;
  display: flex;
  flex-direction: column;
  gap: 13px;
}
li {
  display: flex;
  align-items: center;
  gap: 10px;
  overflow-wrap: anywhere;
}
.step-marker {
  width: 20px;
  height: 20px;
  flex: none;
  border: 1px solid var(--yz-border-strong);
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 10px;
  color: var(--yz-muted);
}
.completed .step-marker {
  color: var(--yz-accent);
  border-color: transparent;
  background: var(--yz-accent-soft);
}
.in_progress .step-marker {
  border-color: var(--yz-accent);
  color: var(--yz-accent);
  box-shadow: 0 0 0 3px var(--yz-accent-soft);
}
.step-content {
  flex: 1;
  font-size: 12px;
}
.completed .step-content {
  color: var(--yz-muted);
}
.step-state {
  font-size: 10px;
  color: var(--yz-faint);
}
</style>
