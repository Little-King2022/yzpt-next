<script setup lang="ts">
import { computed } from 'vue'
import Icon from '../app/Icon.vue'
import { t } from '../app/i18n'
import { loadingStages } from './launch'
import type { WorkspaceLoadPhase } from '../stores/workbench'
import type { WorkbenchMode } from '../workbench/mode'

const props = defineProps<{
  phase: WorkspaceLoadPhase | null
  name: string
  mode: WorkbenchMode
  error: string
}>()
defineEmits<{ retry: [] }>()

const stage = computed(() => loadingStages[props.phase ?? 'connect'])
</script>

<template>
  <section
    class="startup workspace-loading"
    :class="[mode, { failed: error }]"
    :data-phase="phase"
    data-testid="workspace-loading"
  >
    <div v-if="mode === 'classic'" class="loading-ribbon" aria-hidden="true">
      <span v-for="button in 7" :key="button" class="placeholder" />
    </div>
    <div class="loading-columns">
      <aside class="loading-rail" aria-hidden="true">
        <span class="placeholder rail-heading" />
        <span
          v-for="width in [78, 62, 69, 52, 72, 47]"
          :key="width"
          class="placeholder rail-item"
          :style="{ width: width + '%' }"
        />
      </aside>
      <div class="loading-center">
        <div class="loading-tabs" aria-hidden="true">
          <span class="placeholder" /><span class="placeholder" />
        </div>
        <div class="loading-stage">
          <div v-if="mode === 'agentic'" class="loading-composer placeholder" aria-hidden="true" />
          <div class="loading-card">
            <span class="loading-mark">
              <Icon :name="error ? 'warning' : 'folder_open'" :size="22" />
            </span>
            <div v-if="error" class="loading-copy" role="alert">
              <h1>{{ t('workspaceLoadFailed') }}</h1>
              <p>{{ error }}</p>
            </div>
            <div v-else class="loading-copy" role="status">
              <h1 v-if="name" :title="name">{{ name }}</h1>
              <p :class="{ 'current-phase': !name }">{{ t(stage.label) }}</p>
            </div>
            <button v-if="error" type="button" class="button primary" @click="$emit('retry')">
              {{ t('workspaceRetry') }}
            </button>
            <div
              v-else
              class="load-meter"
              role="progressbar"
              :aria-label="t('workspaceLoadingProgress')"
              aria-valuemin="0"
              aria-valuemax="100"
              :aria-valuenow="stage.progress"
              :aria-valuetext="`${t(stage.label)} · ${stage.progress}%`"
              :style="{ '--load-progress': `${stage.progress}%` }"
            >
              <div class="load-meter-track"><span /></div>
              <span class="load-meter-value">{{ stage.progress }}%</span>
            </div>
          </div>
        </div>
      </div>
      <aside class="loading-rail loading-inspector" aria-hidden="true">
        <span class="placeholder rail-heading" />
        <span
          v-for="width in [74, 55, 68, 81]"
          :key="width"
          class="placeholder rail-item"
          :style="{ width: width + '%' }"
        />
      </aside>
    </div>
    <div class="loading-footer" aria-hidden="true"><span class="placeholder" /></div>
  </section>
</template>

<style scoped>
.workspace-loading {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-height: 0;
  background: var(--yz-bg);
}
.loading-ribbon,
.loading-footer,
.loading-tabs {
  flex: none;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 16px;
  background: var(--yz-panel);
}
.loading-ribbon {
  height: 72px;
  border-bottom: 1px solid var(--yz-border);
}
.loading-ribbon .placeholder {
  width: 44px;
  height: 35px;
}
.loading-footer {
  height: 24px;
  border-top: 1px solid var(--yz-border);
}
.loading-footer .placeholder {
  width: 60px;
  height: 6px;
}
.loading-columns {
  display: grid;
  flex: 1;
  min-height: 0;
  grid-template-columns: clamp(145px, 19%, 264px) minmax(0, 1fr) clamp(160px, 22%, 312px);
}
.loading-rail {
  padding: 21px 16px;
  background: var(--yz-panel);
  border-right: 1px solid var(--yz-border);
}
.agentic .loading-rail:first-child {
  background: var(--yz-chrome);
}
.loading-inspector {
  border-right: none;
  border-left: 1px solid var(--yz-border);
}
.placeholder {
  position: relative;
  display: block;
  overflow: hidden;
  border-radius: 5px;
  background: var(--yz-hover);
}
.placeholder::after {
  position: absolute;
  inset: 0;
  content: '';
  background: linear-gradient(105deg, transparent 20%, var(--yz-panel) 50%, transparent 80%);
  opacity: 0.9;
  animation: placeholder-sweep 1.9s linear infinite;
}
.rail-item:nth-child(even)::after {
  animation-delay: -180ms;
}
.rail-heading {
  width: 36%;
  height: 12px;
  margin-bottom: 28px;
}
.rail-item {
  height: 9px;
  margin-bottom: 19px;
}
.rail-item:nth-child(3n) {
  margin-left: 15px;
}
.loading-center {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.loading-tabs {
  height: 39px;
  border-bottom: 1px solid var(--yz-border);
}
.agentic .loading-tabs {
  display: none;
}
.loading-tabs .placeholder {
  width: 62px;
  height: 9px;
}
.loading-stage {
  position: relative;
  display: grid;
  flex: 1;
  min-height: 0;
  place-items: center;
  padding: 20px;
  background-color: var(--yz-subtle);
}
.classic .loading-stage {
  background-image:
    linear-gradient(var(--yz-border) 1px, transparent 1px),
    linear-gradient(90deg, var(--yz-border) 1px, transparent 1px);
  background-size: 48px 48px;
}
.loading-composer {
  position: absolute;
  right: 7%;
  bottom: 28px;
  left: 7%;
  height: 70px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-xl);
}
.loading-card {
  position: relative;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 16px;
  width: min(100%, 410px);
  padding: 22px;
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-xl);
  background: var(--yz-panel);
  box-shadow: var(--yz-shadow);
}
.loading-mark {
  display: grid;
  width: 44px;
  height: 44px;
  place-items: center;
  border-radius: var(--yz-radius-lg);
  color: var(--yz-accent);
  background: var(--yz-accent-soft);
}
.failed .loading-mark {
  color: var(--yz-danger);
  background: var(--yz-danger-soft);
}
.loading-copy h1,
.current-phase {
  margin: 0;
  overflow: hidden;
  color: var(--yz-text);
  font-size: var(--yz-fs-lg);
  font-weight: 650;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.loading-copy p:not(.current-phase) {
  margin: 4px 0 0;
  color: var(--yz-muted);
  overflow-wrap: anywhere;
}
.load-meter {
  grid-column: 1 / -1;
}
.loading-card button {
  grid-column: 2;
  justify-self: start;
}
@keyframes placeholder-sweep {
  from {
    transform: translateX(-100%);
  }
  to {
    transform: translateX(100%);
  }
}
@media (max-width: 760px) {
  .loading-columns {
    grid-template-columns: 120px minmax(0, 1fr);
  }
  .loading-inspector {
    display: none;
  }
}
:root[data-motion='reduced'] .placeholder::after {
  content: none;
}
</style>
