<script setup lang="ts">
import { ref } from 'vue'
import { t } from '../../app/i18n'
const props = defineProps<{ count: number }>()
const model = defineModel<number[]>({ required: true })
const dragged = ref(-1)
function toggle(value: number) {
  model.value = model.value.includes(value)
    ? model.value.filter((item) => item !== value)
    : [...model.value, value]
}
function move(index: number, target: number) {
  if (index < 0 || target < 0 || target >= model.value.length) return
  const values = [...model.value]
  values.splice(target, 0, values.splice(index, 1)[0])
  model.value = values
}
</script>
<template>
  <div class="band-list">
    <span>{{ t('bands') }}</span>
    <div class="button-row">
      <button
        v-for="index in props.count"
        :key="index"
        class="chip selectable"
        :class="{ active: model.includes(index) }"
        @click="toggle(index)"
      >
        {{ index }}
      </button>
    </div>
    <div
      v-for="(band, index) in model"
      :key="band"
      draggable="true"
      class="button-row"
      @dragstart="dragged = index"
      @dragover.prevent
      @drop.prevent="move(dragged, index)"
    >
      <span class="mono">{{ index + 1 }} · {{ t('band') }} {{ band }}</span
      ><button class="button small" :disabled="index === 0" @click="move(index, index - 1)">
        {{ t('moveUp') }}</button
      ><button
        class="button small"
        :disabled="index === model.length - 1"
        @click="move(index, index + 1)"
      >
        {{ t('moveDown') }}
      </button>
    </div>
  </div>
</template>
