<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useDialogLayer } from '../../ui/layers'
import { useModelops } from '../../stores/modelops'
import { useWorkbench } from '../../stores/workbench'
import { mt } from '../zh-CN'

/** Hugging Face endpoint and write-only access token (D-73); the token is never shown again. */
const open = defineModel<boolean>({ required: true })
const store = useModelops(),
  workbench = useWorkbench()
const { layer, canCloseOnEscape } = useDialogLayer(() => open.value)
const configured = computed(() => !!store.hub?.token_configured)
const endpoint = ref(''),
  token = ref(''),
  busy = ref(false)
watch(open, (value) => {
  if (value) {
    endpoint.value = store.hub?.endpoint ?? 'https://huggingface.co'
    token.value = ''
  }
})
async function save(clear = false) {
  busy.value = true
  try {
    const done = await workbench.perform(async () => {
      await store.saveHub({
        endpoint: endpoint.value.trim() || null,
        token: clear ? null : token.value.trim() || null,
        clear_token: clear,
      })
      return true
    })
    if (done && !clear) open.value = false
    token.value = ''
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
    :title="mt('hub')"
    width="460px"
    append-to-body
    class="agent-dialog"
  >
    <el-form label-position="top" @submit.prevent="save()">
      <el-form-item :label="mt('hubEndpoint')">
        <el-input v-model="endpoint" placeholder="https://huggingface.co" />
      </el-form-item>
      <el-form-item :label="mt('hubToken')">
        <el-input
          v-model="token"
          type="password"
          show-password
          autocomplete="off"
          :placeholder="mt(configured ? 'tokenConfigured' : 'tokenMissing')"
        />
      </el-form-item>
    </el-form>
    <template #footer>
      <button v-if="configured" type="button" class="button" :disabled="busy" @click="save(true)">
        {{ mt('clearToken') }}
      </button>
      <button type="button" class="button" @click="open = false">{{ mt('cancel') }}</button>
      <button type="button" class="button primary" :disabled="busy" @click="save()">{{ mt('save') }}</button>
    </template>
  </el-dialog>
</template>
