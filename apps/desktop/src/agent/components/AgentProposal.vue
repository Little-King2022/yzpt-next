<script setup lang="ts">
import { computed, ref } from 'vue'
import type { components } from '../../api/schema'
import { api, unwrap } from '../../api/client'
import { t, type TextKey } from '../../app/i18n'
import Icon from '../../app/Icon.vue'
import { useDialogLayer } from '../../ui/layers'
import { useAgent } from '../../stores/agent'
import { useWorkbench } from '../../stores/workbench'
const props = defineProps<{ proposal: components['schemas']['ProposalView'] }>()
const agent = useAgent(),
  workbench = useWorkbench()
const busy = ref(false),
  previewOpen = ref(false)
const { layer: previewLayer, canCloseOnEscape: canClosePreviewOnEscape } = useDialogLayer(() => previewOpen.value)
const states: Record<string, TextKey> = {
  pending: 'proposalPending',
  applied: 'proposalApplied',
  conflict: 'proposalConflict',
  rejected: 'proposalRejected',
}
const reasons: Record<string, TextKey> = {
  saved_revision_changed: 'proposalSavedChanged',
  draft_revision_changed: 'proposalDraftChanged',
  unsaved_draft: 'proposalUnsaved',
  manual_takeover: 'manualTakeover',
}
const rows = computed(() =>
  props.proposal.diff.flatMap((item, index) => {
    const before = item.before as { properties: Record<string, unknown>; geometry: unknown }
    const after = item.after as { properties: Record<string, unknown>; geometry: unknown }
    const change = props.proposal.changes[index]
    return Object.keys(change.properties || {}).map((field) => ({
      plot: String(before.properties.plot_code || item.plot_id),
      field: field === 'name' ? t('name') : field,
      before: before.properties[field] ?? '—',
      after: after.properties[field] ?? '—',
    }))
  }),
)
function rings(value: unknown): number[][][] {
  if (!value || typeof value !== 'object') return []
  const geometry = value as { type: string; coordinates: number[][][] | number[][][][] }
  const result =
    geometry.type === 'MultiPolygon'
      ? (geometry.coordinates as number[][][][]).flat()
      : (geometry.coordinates as number[][][])
  return Array.isArray(result)
    ? result.filter(
        (ring) =>
          Array.isArray(ring) &&
          ring.every(
            (p) =>
              Array.isArray(p) && p.length >= 2 && Number.isFinite(p[0]) && Number.isFinite(p[1]),
          ),
      )
    : []
}
const geometries = computed(() =>
  props.proposal.diff.flatMap((item, index) => {
    if (!props.proposal.changes[index]?.geometry) return []
    const before = rings((item.before as { geometry: unknown }).geometry)
    const after = rings((item.after as { geometry: unknown }).geometry)
    const points = [...before, ...after].flat()
    if (!points.length) return []
    const [minX, minY, maxX, maxY] = points.reduce(
      (bounds, p) => [
        Math.min(bounds[0], p[0]),
        Math.min(bounds[1], p[1]),
        Math.max(bounds[2], p[0]),
        Math.max(bounds[3], p[1]),
      ],
      [Infinity, Infinity, -Infinity, -Infinity],
    )
    const scale = Math.min(260 / (maxX - minX || 1), 140 / (maxY - minY || 1))
    const path = (polygons: number[][][]) =>
      polygons
        .map(
          (ring) =>
            ring
              .map(
                (p, i) =>
                  `${i ? 'L' : 'M'}${12 + (p[0] - minX) * scale},${12 + (maxY - p[1]) * scale}`,
              )
              .join(' ') + ' Z',
        )
        .join(' ')
    return [{ id: String(item.plot_id), before: path(before), after: path(after) }]
  }),
)
async function action(kind: 'apply' | 'reject' | 'rebase') {
  if (busy.value) return
  busy.value = true
  try {
    await workbench.perform(async () => {
      await workbench.flushDraft()
      const params = {
        params: { path: { proposal_id: props.proposal.id } },
        body: { request_id: crypto.randomUUID(), expected_version: props.proposal.version },
      }
      const result =
        kind === 'apply'
          ? unwrap(await api().POST('/api/v1/agent/proposals/{proposal_id}:apply', params))
          : kind === 'reject'
            ? unwrap(await api().POST('/api/v1/agent/proposals/{proposal_id}:reject', params))
            : unwrap(await api().POST('/api/v1/agent/proposals/{proposal_id}:rebase', params))
      if (result.state === 'applied' && result.applied_revision != null)
        await workbench.syncSavedPlots(result.observation_id, result.applied_revision)
      await agent.refresh()
      previewOpen.value = false
    })
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <article class="agent-proposal" :class="proposal.state" :data-proposal="proposal.id">
    <header>
      <span class="proposal-icon"><Icon name="table_edit" :size="18" /></span>
      <div class="proposal-heading">
        <strong>{{ proposal.title }}</strong
        ><span
          >{{ t('savedRevision') }} {{ proposal.base_revision
          }}<template v-if="proposal.applied_revision != null">
            → {{ proposal.applied_revision }}</template
          ></span
        >
      </div>
      <span class="proposal-state">{{ t(states[proposal.state]) }}</span>
    </header>
    <div v-if="proposal.conflicts?.length" class="proposal-conflicts">
      <span v-for="reason in proposal.conflicts" :key="reason"
        ><Icon name="warning" :size="13" />{{ reasons[reason] ? t(reasons[reason]) : reason }}</span
      >
    </div>
    <div class="proposal-actions">
      <button class="agent-text-action" @click="previewOpen = true">
        {{ t('proposalPreview') }}<Icon name="chevron_right" :size="12" /></button
      ><span class="spacer" /><button
        v-if="proposal.state === 'conflict'"
        class="agent-text-action"
        :disabled="busy"
        @click="workbench.perform(() => agent.handoff('takeover', proposal.run_id))"
      >
        {{ t('manualTakeover') }}
      </button>
    </div>
    <el-dialog
      v-model="previewOpen"
      :z-index="previewLayer"
      :close-on-press-escape="canClosePreviewOnEscape"
      class="agent-dialog proposal-dialog"
      :title="proposal.title"
      width="min(740px, 90vw)"
      append-to-body
    >
      <div class="proposal-version-bar">
        <span>{{ t('savedRevision') }} {{ proposal.base_revision }}</span
        ><span v-if="proposal.current_revision != null"
          >{{ t('proposalCurrentRevision') }} {{ proposal.current_revision }}</span
        ><span class="status-tag">{{ t(states[proposal.state]) }}</span>
      </div>
      <div class="proposal-table-scroll">
        <table class="proposal-diff">
          <thead>
            <tr>
              <th>{{ t('plotCode') }}</th>
              <th>{{ t('attribute') }}</th>
              <th>{{ t('proposalBefore') }}</th>
              <th>{{ t('proposalAfter') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, index) in rows" :key="index">
              <td class="mono">{{ row.plot }}</td>
              <td>{{ row.field }}</td>
              <td class="diff-before">{{ row.before }}</td>
              <td class="diff-after">{{ row.after }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-for="geometry in geometries" :key="geometry.id" class="proposal-geometry">
        <div>
          <span class="diff-before">{{ t('proposalBefore') }}</span> /
          <span class="diff-after">{{ t('proposalAfter') }}</span>
        </div>
        <svg viewBox="0 0 284 164" :aria-label="t('proposalGeometry')" role="img">
          <path
            :d="geometry.before"
            fill="none"
            stroke="var(--yz-warning)"
            stroke-width="2"
            stroke-dasharray="4 3"
          />
          <path :d="geometry.after" fill="none" stroke="var(--yz-accent)" stroke-width="2" />
        </svg>
      </div>
      <div v-if="proposal.conflicts?.length" class="proposal-conflicts">
        <span v-for="reason in proposal.conflicts" :key="reason">{{
          reasons[reason] ? t(reasons[reason]) : reason
        }}</span>
      </div>
      <template #footer
        ><button class="button" @click="previewOpen = false">{{ t('close') }}</button
        ><template v-if="['pending', 'conflict'].includes(proposal.state)"
          ><button class="button" :disabled="busy" @click="action('reject')">
            {{ t('proposalReject') }}</button
          ><button
            v-if="proposal.state === 'conflict'"
            class="button primary"
            :disabled="busy"
            @click="action('rebase')"
          >
            {{ t('proposalRebase') }}</button
          ><button v-else class="button primary" :disabled="busy" @click="action('apply')">
            {{ t('proposalApply') }}
          </button></template
        ></template
      >
    </el-dialog>
  </article>
</template>
<style scoped>
.agent-proposal {
  border: 1px solid var(--yz-border);
  border-radius: var(--yz-radius-lg);
  margin: 12px 0;
  overflow: hidden;
  background: var(--yz-panel);
  animation: agent-enter 200ms;
}
.agent-proposal.conflict {
  border-color: color-mix(in srgb, var(--yz-warning) 40%, var(--yz-border));
}
header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 16px;
}
.proposal-icon {
  padding: 9px;
  background: var(--yz-subtle);
  border-radius: var(--yz-radius-lg);
  display: flex;
  color: var(--yz-accent);
}
.proposal-heading {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}
.proposal-heading strong {
  font-size: 13px;
  font-weight: 550;
  overflow-wrap: anywhere;
}
.proposal-heading > span {
  font-size: 10px;
  color: var(--yz-muted);
}
.proposal-state {
  font-size: 11px;
  color: var(--yz-accent);
}
.conflict .proposal-state {
  color: var(--yz-warning);
}
.proposal-actions {
  display: flex;
  align-items: center;
  padding: 7px 12px;
  background: var(--yz-subtle);
  border-top: 1px solid var(--yz-border);
}
.proposal-actions button {
  display: flex;
  align-items: center;
  gap: 4px;
}
.proposal-conflicts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 0 16px 14px;
  color: var(--yz-warning);
  font-size: 11px;
}
.proposal-conflicts span {
  display: flex;
  align-items: center;
  gap: 5px;
}
.proposal-version-bar {
  display: flex;
  align-items: center;
  gap: 16px;
  margin: 0 0 20px;
  color: var(--yz-muted);
  font-size: 12px;
}
.proposal-table-scroll {
  max-height: 340px;
  overflow: auto;
  margin-bottom: 16px;
}
.proposal-diff {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}
.proposal-diff th,
.proposal-diff td {
  text-align: left;
  padding: 12px;
  border-bottom: 1px solid var(--yz-border);
  overflow-wrap: anywhere;
  max-width: 220px;
}
.proposal-diff th {
  background: var(--yz-subtle);
  color: var(--yz-muted);
  font-weight: 400;
}
.diff-before {
  color: var(--yz-warning);
}
.diff-after {
  color: var(--yz-accent);
}
.proposal-geometry {
  border: 1px solid var(--yz-border);
  padding: 12px;
  border-radius: var(--yz-radius-lg);
  margin: 12px 0;
}
.proposal-geometry svg {
  width: 100%;
  height: 180px;
}
</style>
