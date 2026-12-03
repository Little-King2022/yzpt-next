<script setup lang="ts">
import { reactive, ref } from 'vue'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { useWorkbench } from '../stores/workbench'
import { useModelops } from '../stores/modelops'
import { mt } from './zh-CN'

const store = useModelops(),
  workbench = useWorkbench(),
  busy = ref(false)
const inspection = ref<Record<string, unknown>>()
const form = reactive<components['schemas']['LeafStudyRequest']>({
  name: '',
  source_dir: '',
  metadata_file: '',
  image_column: 'file_name',
  checkpoint: '',
  model_type: 'vit_h',
  device: 'auto',
  resize_factor: 0.5,
  points_per_side: 32,
  points_per_batch: 16,
  pred_iou_threshold: 0.88,
  stability_threshold: 0.95,
  crop_layers: 1,
  min_mask_region_area: 200,
  color_mode: 'rgb',
  mask_merge: 'union',
  method_source: '',
})
async function act(extract: boolean) {
  busy.value = true
  try {
    await workbench.perform(async () => {
      form.source_dir = await window.yzpt.dialogs.authorizeDirectory(form.source_dir)
      if (!extract) {
        inspection.value = unwrap(
          await api().POST('/api/v1/cv/image-studies/leaf:inspect', {
            body: {
              source_dir: form.source_dir,
              metadata_file: form.metadata_file,
              image_column: form.image_column,
            },
          }),
        )
        return
      }
      await window.yzpt.dialogs.authorizeDirectory(form.checkpoint.replace(/[\\/][^\\/]+$/, ''))
      store.jobs.unshift(
        unwrap(
          await api().POST('/api/v1/cv/image-studies/leaf', {
            body: form,
            headers: { 'Idempotency-Key': crypto.randomUUID() },
          }),
        ),
      )
    })
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <form class="leaf-form" @submit.prevent="act(true)">
    <label>{{ mt('studyName') }}<input v-model="form.name" required /></label>
    <label>{{ mt('imageDirectory') }}<input v-model="form.source_dir" required /></label>
    <label
      >{{ mt('metadataFile')
      }}<input v-model="form.metadata_file" placeholder="metadata.csv" required
    /></label>
    <label>{{ mt('imageColumn') }}<input v-model="form.image_column" required /></label>
    <label
      >{{ mt('studyCheckpoint')
      }}<input v-model="form.checkpoint" placeholder="sam_vit_h.pth" required
    /></label>
    <label>{{ mt('studyMethodSource') }}<input v-model="form.method_source" required /></label>
    <details>
      <summary>{{ mt('studyAdvanced') }}</summary>
      <div class="leaf-options">
        <label
          >{{ mt('studyModelType')
          }}<select v-model="form.model_type">
            <option>vit_h</option>
            <option>vit_l</option>
            <option>vit_b</option>
          </select></label
        >
        <label
          >{{ mt('studyColorMode')
          }}<select v-model="form.color_mode">
            <option value="rgb">{{ mt('studyColorRgb') }}</option>
            <option value="reference_bgr">{{ mt('studyColorReference') }}</option>
          </select></label
        >
        <label
          >{{ mt('studyMaskMerge')
          }}<select v-model="form.mask_merge">
            <option value="union">{{ mt('studyMaskUnion') }}</option>
            <option value="xor">{{ mt('studyMaskXor') }}</option>
          </select></label
        >
        <label
          >{{ mt('studyResize')
          }}<input v-model.number="form.resize_factor" type="number" min="0.01" max="1" step="0.01"
        /></label>
        <label
          >{{ mt('studyPoints')
          }}<input v-model.number="form.points_per_side" type="number" min="1" max="128"
        /></label>
        <label
          >{{ mt('studyBatch')
          }}<input v-model.number="form.points_per_batch" type="number" min="1" max="64"
        /></label>
        <label
          >{{ mt('studyPredIou')
          }}<input
            v-model.number="form.pred_iou_threshold"
            type="number"
            min="0.01"
            max="0.99"
            step="0.01"
        /></label>
        <label
          >{{ mt('studyStability')
          }}<input
            v-model.number="form.stability_threshold"
            type="number"
            min="0.01"
            max="0.99"
            step="0.01"
        /></label>
        <label
          >{{ mt('studyCropLayers')
          }}<input v-model.number="form.crop_layers" type="number" min="0" max="2"
        /></label>
        <label
          >{{ mt('studyMinRegion')
          }}<input v-model.number="form.min_mask_region_area" type="number" min="0"
        /></label>
        <label
          >{{ mt('device')
          }}<select v-model="form.device">
            <option value="auto">{{ mt('deviceAuto') }}</option>
            <option value="cpu">CPU</option>
            <option value="cuda:0">CUDA 0</option>
          </select></label
        >
      </div>
    </details>
    <div class="leaf-actions">
      <button type="button" class="button" :disabled="busy" @click="act(false)">
        {{ mt('studyInspect') }}</button
      ><button class="button primary" :disabled="busy">{{ mt('studyExtract') }}</button
      ><span v-if="inspection">{{ inspection.image_count }} {{ mt('studyImages') }}</span>
    </div>
  </form>
</template>

<style scoped>
.leaf-form,
.leaf-options {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.leaf-form {
  padding: 16px;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
}
label {
  display: grid;
  gap: 6px;
  font-size: var(--yz-fs-sm);
  min-width: 0;
}
input,
select {
  width: 100%;
  min-width: 0;
  padding: 7px 9px;
  border: 1px solid var(--yz-border);
  border-radius: 6px;
  background: var(--yz-panel);
  color: var(--yz-text);
}
details,
.leaf-actions {
  grid-column: 1 / -1;
}
summary {
  cursor: pointer;
  margin-bottom: 10px;
  font-size: var(--yz-fs-sm);
}
.leaf-actions {
  display: flex;
  gap: 8px;
  align-items: center;
}
</style>
