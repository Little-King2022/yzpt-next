<script setup lang="ts">
import YSelect from '../ui/YSelect.vue'
import { useDialogLayer } from '../ui/layers'
import { computed, reactive, ref, watch } from 'vue'
import { useWorkbench } from '../stores/workbench'
import { api, unwrap } from '../api/client'
import { t } from '../app/i18n'
import Icon from '../app/Icon.vue'

const open = defineModel<boolean>({ default: false })
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
const emit = defineEmits<{ created: [id: string] }>()
const store = useWorkbench(),
  busy = ref(false)
const roles = ['blue', 'green', 'red', 'rededge', 'rededge2', 'nir', 'other']
const kinds = [
  { value: 'rgb', label: 'RGB' },
  { value: 'multispectral', label: 'Multispectral' },
  { value: 'lidar', label: 'LiDAR' },
] as const
const form = reactive({
  name: '',
  kind: 'multispectral' as 'rgb' | 'multispectral' | 'lidar',
  bands: [] as { name: string; role: string; center_nm?: number }[],
})
watch(open, (value) => {
  if (!value) return
  Object.assign(form, {
    name: '',
    kind: 'multispectral',
    bands: [
      { name: 'Blue', role: 'blue', center_nm: 450 },
      { name: 'Green', role: 'green', center_nm: 560 },
      { name: 'Red', role: 'red', center_nm: 650 },
      { name: 'Red edge', role: 'rededge', center_nm: 730 },
      { name: 'NIR', role: 'nir', center_nm: 840 },
    ],
  })
})
const canSubmit = computed(
  () => !!form.name.trim() && form.bands.length > 0 && form.bands.every((band) => band.name.trim()),
)
async function submit() {
  busy.value = true
  await store.perform(async () => {
    const record = unwrap(
      await api().POST('/api/v1/sensors', {
        body: {
          name: form.name.trim(),
          kind: form.kind,
          bands: form.bands.map((band, index) => ({
            index: index + 1,
            name: band.name.trim(),
            role: band.role,
            ...(band.center_nm ? { center_nm: band.center_nm } : {}),
          })),
        },
      }),
    )
    store.sensors = unwrap(await api().GET('/api/v1/sensors'))
    emit('created', record.id)
    open.value = false
  })
  busy.value = false
}
</script>
<template>
  <el-dialog
    v-model="open"
    :z-index="layer"
    :close-on-press-escape="canCloseOnEscape"
    width="560px"
    append-to-body
    :close-on-click-modal="false"
    class="app-dialog"
  >
    <template #header>
      <div class="dialog-title">
        <span class="dialog-icon"><Icon name="camera" :size="18" /></span
        ><span>{{ t('add') }}{{ t('sensor') }}</span>
      </div>
    </template>
    <div class="dialog-form">
      <div class="field-row">
        <label class="field">
          <span>{{ t('name') }}</span>
          <el-input v-model="form.name" :aria-label="t('name')" placeholder="MS600 Pro" />
        </label>
        <div class="field">
          <span>{{ t('sensor') }}</span>
          <div class="segmented">
            <button
              v-for="kind in kinds"
              :key="kind.value"
              type="button"
              :class="{ active: form.kind === kind.value }"
              @click="form.kind = kind.value"
            >
              {{ kind.label }}
            </button>
          </div>
        </div>
      </div>
      <table class="edit-table">
        <thead>
          <tr>
            <th>#</th>
            <th>{{ t('name') }}</th>
            <th>{{ t('band') }}</th>
            <th>nm</th>
            <th />
          </tr>
        </thead>
        <tbody>
          <tr v-for="(band, index) in form.bands" :key="index">
            <td class="mono muted">{{ index + 1 }}</td>
            <td><el-input v-model="band.name" :aria-label="t('name')" /></td>
            <td>
              <YSelect
                v-model="band.role"
                :options="roles.map((role) => ({ value: role, label: role }))"
                :aria-label="t('band')"
                width="100%"
              />
            </td>
            <td>
              <el-input-number
                v-model="band.center_nm"
                :min="300"
                :max="2500"
                :value-on-clear="null"
                controls-position="right"
                aria-label="nm"
              />
            </td>
            <td>
              <button
                class="icon-button"
                type="button"
                :aria-label="t('remove')"
                @click="form.bands.splice(index, 1)"
              >
                <Icon name="dismiss" :size="12" />
              </button>
            </td>
          </tr>
        </tbody>
      </table>
      <button
        class="button"
        type="button"
        @click="form.bands.push({ name: `Band ${form.bands.length + 1}`, role: 'other' })"
      >
        <Icon name="add" :size="14" />{{ t('add') }}{{ t('band') }}
      </button>
    </div>
    <template #footer>
      <div class="dialog-footer">
        <span class="spacer" />
        <button class="button" type="button" @click="open = false">{{ t('cancel') }}</button>
        <button class="button primary" type="button" :disabled="!canSubmit || busy" @click="submit">
          {{ t('save') }}
        </button>
      </div>
    </template>
  </el-dialog>
</template>
