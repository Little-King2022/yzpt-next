<script setup lang="ts">
import { ref, watch } from 'vue'
import { useDialogLayer } from '../../ui/layers'
import { annotationApi, type AnnotationSpec, type Geometry } from './api'
import { mt } from '../zh-CN'

const open = defineModel<boolean>({ required: true })
const props = defineProps<{
  taskId: string
  taskType: string
  taskClasses: string[]
  spec: AnnotationSpec | null
}>()
const emit = defineEmits<{ saved: [] }>()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
const classes = ref<AnnotationSpec['classes']>([])
const geometry = ref<Geometry>('box')
const tileSize = ref<number>()
const gsd = ref<number>()
const busy = ref(false)
const error = ref('')
const choices: Record<string, Geometry[]> = {
  object_detection: ['box'],
  instance_segmentation: ['polygon', 'mask'],
  semantic_segmentation: ['polygon', 'mask'],
  image_classification: ['class'],
}
const options = () => choices[props.taskType] ?? []
function addClass(name = '') {
  classes.value.push({ name, description: '', target_count: 0, examples: [] })
}
function lines(event: Event) {
  return (event.target as HTMLTextAreaElement).value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}
watch(open, (value) => {
  if (!value) return
  error.value = ''
  geometry.value = props.spec?.geometry ?? options()[0] ?? 'box'
  tileSize.value = props.spec?.tile_size ?? undefined
  gsd.value = props.spec?.gsd ?? undefined
  classes.value =
    props.spec?.classes.map((item) => ({ ...item, examples: [...(item.examples ?? [])] })) ?? []
  if (!classes.value.length)
    for (const name of props.taskClasses.length ? props.taskClasses : ['']) addClass(name)
})
async function save() {
  busy.value = true
  error.value = ''
  try {
    await annotationApi.putSpec(props.taskId, {
      classes: classes.value.map((item) => ({ ...item, prompt: item.prompt?.trim() || null })),
      geometry: geometry.value,
      tile_size: tileSize.value || null,
      gsd: gsd.value || null,
    })
    emit('saved')
    open.value = false
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : mt('annotationError')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-dialog
    v-model="open"
    :z-index="layer"
    :close-on-press-escape="canCloseOnEscape"
    :title="mt('annotation_spec')"
    width="min(660px, 94vw)"
    append-to-body
    class="agent-dialog"
  >
    <form class="spec-form" @submit.prevent="save">
      <div class="spec-fields">
        <label
          >{{ mt('annotationGeometry') }}
          <select v-model="geometry">
            <option v-for="option in options()" :key="option" :value="option">
              {{ mt(option) }}
            </option>
          </select>
        </label>
        <label
          >{{ mt('annotationTileSize') }}
          <input v-model.number="tileSize" type="number" min="32" max="16384" placeholder="640"
        /></label>
        <label
          >{{ mt('annotationGsd') }}
          <input v-model.number="gsd" type="number" min="0.000001" step="any" placeholder="0.005"
        /></label>
      </div>
      <fieldset v-for="(item, index) in classes" :key="index" class="spec-class">
        <div class="class-fields">
          <label
            >{{ mt('annotationClass') }}
            <input
              v-model.trim="item.name"
              required
              maxlength="100"
              :readonly="!!taskClasses.length"
            />
          </label>
          <label
            >{{ mt('annotationTarget') }}
            <input
              v-model.number="item.target_count"
              type="number"
              min="0"
              required
              max="10000000"
            />
          </label>
          <button
            v-if="!taskClasses.length && classes.length > 1"
            class="button small"
            type="button"
            @click="classes.splice(index, 1)"
          >
            {{ mt('remove') }}
          </button>
        </div>
        <label
          >{{ mt('annotationDescription') }}<input v-model="item.description" maxlength="500"
        /></label>
        <template v-if="geometry !== 'class'">
          <label>
            {{ mt('annotationEnglishPrompt') }}
            <input v-model="item.prompt" maxlength="120" placeholder="rice panicle" />
          </label>
          <label>
            {{ mt('annotationAlternativePrompts') }}
            <textarea
              :value="item.alternative_prompts?.join('\n')"
              rows="2"
              placeholder="panicle"
              @change="item.alternative_prompts = lines($event)"
            />
          </label>
        </template>
        <label
          >{{ mt('annotationExamples') }}
          <textarea
            :value="item.examples?.join('\n')"
            @change="item.examples = lines($event)"
            rows="2"
          />
        </label>
      </fieldset>
      <button
        v-if="!taskClasses.length"
        type="button"
        class="button small add-class"
        @click="addClass()"
      >
        {{ mt('annotationAddClass') }}
      </button>
      <p v-if="error" class="annotation-error" role="alert">{{ error }}</p>
      <footer>
        <button type="button" class="button" @click="open = false">{{ mt('cancel') }}</button>
        <button type="submit" class="button primary" :disabled="busy">
          {{ mt('annotationSaveSpec') }}
        </button>
      </footer>
    </form>
  </el-dialog>
</template>

<style scoped>
.spec-form,
.spec-class,
label {
  display: grid;
  gap: 10px;
}
.spec-form {
  max-height: 68vh;
  overflow: auto;
  padding: 2px 4px 2px 2px;
}
label {
  align-content: start;
  color: var(--yz-muted);
  font-size: var(--yz-fs-xs);
  gap: 5px;
}
.spec-fields,
.class-fields {
  display: grid;
  gap: 10px;
  align-items: end;
}
.spec-fields {
  grid-template-columns: repeat(3, minmax(0, 1fr));
}
.class-fields {
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr) auto;
}
.spec-class {
  margin: 0;
  border: 1px solid var(--yz-border);
  border-radius: 10px;
  background: var(--yz-subtle);
  padding: 12px;
  gap: 10px;
}
input,
select,
textarea {
  width: 100%;
  color: var(--yz-text);
  background: var(--yz-bg);
  border: 1px solid var(--yz-border);
  border-radius: 8px;
  padding: 7px 10px;
  font-size: var(--yz-fs-sm);
  transition: border-color 120ms var(--yz-ease);
}
input,
select {
  height: 34px;
}
input:focus,
select:focus,
textarea:focus {
  outline: none;
  border-color: var(--yz-accent);
}
.add-class {
  justify-self: start;
}
footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 4px;
}
footer .button {
  height: 36px;
  padding: 0 16px;
}
.annotation-error {
  margin: 0;
  color: var(--yz-error);
}
</style>
