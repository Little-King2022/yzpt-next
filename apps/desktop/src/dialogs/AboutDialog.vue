<!-- SPDX-License-Identifier: AGPL-3.0-only -->
<script setup lang="ts">
import { computed, ref } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import type { components } from '../api/schema'
import { t } from '../app/i18n'
import AppDialog from './AppDialog.vue'
import BrandMark from '../shell/BrandMark.vue'

const store = useWorkbench()
const about = ref<components['schemas']['About'] | null>(null),
  query = ref('')
const dependencies = computed(() =>
  (about.value?.dependencies || []).filter(
    (item) =>
      !query.value ||
      `${item.name} ${item.license}`.toLowerCase().includes(query.value.toLowerCase()),
  ),
)
async function open() {
  query.value = ''
  if (!about.value)
    await store.perform(async () => {
      about.value = unwrap(await api().GET('/api/v1/about'))
    })
}
</script>
<template>
  <AppDialog
    :name="['about', 'licenses']"
    :title="store.dialog === 'licenses' ? t('licenses') : t('about')"
    width="620px"
    hide-footer
    @open="open"
  >
    <div v-if="store.dialog === 'about'" class="about">
      <BrandMark :size="56" />
      <h2>{{ t('app') }}</h2>
      <dl class="property-list">
        <dt>{{ t('version') }}</dt>
        <dd class="mono">{{ about?.version || '—' }}</dd>
        <dt>{{ t('license') }}</dt>
        <dd class="mono">{{ about?.license || 'AGPL-3.0-only' }}</dd>
        <dt>GPU</dt>
        <dd class="mono">{{ store.gpu }}</dd>
      </dl>
      <p class="muted">Electron · Vue 3 · FastAPI · OpenLayers · GDAL · ONNX Runtime</p>
      <button class="button" type="button" @click="store.dialog = 'licenses'">
        {{ t('dependencies') }} · {{ about?.dependencies.length || 0 }}
      </button>
    </div>
    <template v-else>
      <el-input v-model="query" :placeholder="t('search')" clearable :aria-label="t('search')" />
      <div class="license-scroll">
        <table class="data-table compact">
          <thead>
            <tr>
              <th>{{ t('name') }}</th>
              <th>{{ t('version') }}</th>
              <th>{{ t('license') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in dependencies" :key="item.ecosystem + item.name">
              <td>{{ item.name }}</td>
              <td class="mono muted">{{ item.version }}</td>
              <td class="mono">{{ item.license }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </AppDialog>
</template>
