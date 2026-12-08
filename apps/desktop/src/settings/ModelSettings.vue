<script setup lang="ts">
import { matchesShortcut } from '../app/shortcuts'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { showErrorToast } from '../ui/errorToast'
import type { components } from '../api/schema'
import { api, unwrap } from '../api/client'
import { confirmAction } from '../app/confirm'
import Icon from '../app/Icon.vue'
import { format, t } from '../app/i18n'
import { useAgent } from '../stores/agent'
import { useWorkbench } from '../stores/workbench'
import YSelect from '../ui/YSelect.vue'
import YSwitch from '../ui/YSwitch.vue'
import ModelOptions from './ModelOptions.vue'

type Profile = components['schemas']['AgentProfile'] & { models: ProfileModel[] }
type ProfileModel = components['schemas']['AgentProfileModel']
type ProfilesView = components['schemas']['AgentProfilesView']
const emit = defineEmits<{ dirtyChange: [dirty: boolean]; savingChange: [saving: boolean] }>()

const openAIAddress = 'https://api.openai.com/v1'
const vertexAddress = 'https://aiplatform.googleapis.com/v1'
const protocols = [
  { value: 'openai-compatible', label: t('providerCompatible') },
  { value: 'openai', label: t('providerOpenAI') },
  { value: 'google-vertex', label: t('providerGoogleVertex') },
]
const palette = ['green', 'blue', 'violet', 'orange']
const agent = useAgent()
const workbench = useWorkbench()
const saved = ref<ProfilesView>()
const profiles = ref<Profile[]>([])
const activeId = ref<string | null>(null)
const selectedId = ref('')
const keyChanges = ref<Record<string, string | null>>({})
const search = ref('')
const saving = ref(false)
watch(saving, (value) => emit('savingChange', value), { flush: 'sync' })
const loadFailed = ref(false)
const discovering = ref('')
const checking = ref('')
const editingModel = ref('')
const addingModel = ref(false)
const modelId = ref('')
const editingProfile = ref(false)
const details = ref<HTMLElement>()
const modelInput = ref<{ focus: () => void }>()

const current = computed(() => profiles.value.find((item) => item.id === selectedId.value))
const emptyProfile: Profile = { id: '', name: '', models: [], provider: 'openai-compatible' }
const profile = computed(() => current.value ?? emptyProfile)
const savedProfile = computed(() =>
  saved.value?.profiles.find((item) => item.id === selectedId.value),
)
const filteredProfiles = computed(() => {
  const query = search.value.trim().toLowerCase()
  return profiles.value.filter((item) =>
    (item.name || t('modelProfileDefaultName')).toLowerCase().includes(query),
  )
})
const normalize = ({
  credential_available: _status,
  ...profile
}: ProfilesView['profiles'][number]) => profile
const dirty = computed(
  () =>
    !!saved.value &&
    (activeId.value !== saved.value.active_profile_id ||
      Object.keys(keyChanges.value).length > 0 ||
      JSON.stringify(profiles.value) !== JSON.stringify(saved.value.profiles.map(normalize))),
)
watch(dirty, (value) => emit('dirtyChange', value), { immediate: true })
const address = (profile: Pick<Profile, 'base_url' | 'provider'>) =>
  profile.base_url?.trim().replace(/\/+$/, '') ||
  (profile.provider === 'openai' ? openAIAddress : '')
function origin(value: string) {
  try {
    return new URL(value).origin
  } catch {
    return ''
  }
}
const requestAddress = computed(() => (current.value ? address(current.value) : ''))
const isVertex = computed(() => profile.value.provider === 'google-vertex')
const requestPath = computed(() =>
  isVertex.value ? '/publishers/google/models/{model}:streamGenerateContent' : '/chat/completions',
)
const addressPlaceholder = computed(() => {
  if (isVertex.value) return `${vertexAddress}/projects/PROJECT_ID/locations/global`
  return profile.value.provider === 'openai' ? openAIAddress : 'https://api.example.com/v1'
})
const changedOrigin = computed(
  () =>
    !!current.value &&
    !!savedProfile.value?.credential_available &&
    origin(requestAddress.value) !== origin(address(savedProfile.value)),
)
const apiKey = computed({
  get: () => keyChanges.value[selectedId.value] ?? '',
  set: (value) => {
    if (value) keyChanges.value[selectedId.value] = value
    else if (keyChanges.value[selectedId.value] !== null) delete keyChanges.value[selectedId.value]
  },
})
const savedKey = computed(
  () =>
    !!savedProfile.value?.credential_available &&
    !changedOrigin.value &&
    keyChanges.value[selectedId.value] !== null,
)
const keyPending = computed(() => selectedId.value in keyChanges.value)
const canFetch = computed(
  () =>
    current.value &&
    savedProfile.value &&
    requestAddress.value &&
    !keyPending.value &&
    current.value.provider === savedProfile.value.provider &&
    requestAddress.value === address(savedProfile.value),
)
function validAddress(value: string) {
  if (!value) return true
  try {
    const parsed = new URL(value)
    return (
      /^https?:\/\//i.test(value) &&
      !/[\s?#\\]/.test(value) &&
      !parsed.username &&
      !parsed.password &&
      !parsed.host.includes('@') &&
      parsed.port !== '0'
    )
  } catch {
    return false
  }
}
const invalid = computed(
  () =>
    profiles.value.some((profile) => !profile.name.trim() || !validAddress(address(profile))) ||
    Object.values(keyChanges.value).some((key) => key !== null && !key.trim()),
)
const duplicateModel = computed(() =>
  current.value?.models?.some((item) => item.model_id === modelId.value.trim()),
)

function apply(value: ProfilesView) {
  saved.value = value
  profiles.value = value.profiles.map((item) => ({
    ...normalize(item),
    models: (item.models ?? []).map((model) => ({ ...model })),
  }))
  activeId.value = value.active_profile_id
  keyChanges.value = {}
  if (!profiles.value.some((item) => item.id === selectedId.value)) {
    select(value.active_profile_id ?? profiles.value[0]?.id ?? '')
  }
}

async function load() {
  loadFailed.value = false
  try {
    apply(unwrap(await api().GET('/api/v1/agent/profiles')))
  } catch {
    loadFailed.value = true
  }
}
onMounted(load)
onBeforeUnmount(() => {
  keyChanges.value = {}
  emit('dirtyChange', false)
  emit('savingChange', false)
})

function select(id: string) {
  selectedId.value = id
  editingModel.value = ''
  editingProfile.value = false
  addingModel.value = false
  modelId.value = ''
  if (details.value) details.value.scrollTop = 0
}

function addProfile() {
  const id = crypto.randomUUID()
  profiles.value.push({
    id,
    name: t('modelProfileDefaultName'),
    provider: 'openai-compatible',
    base_url: null,
    enabled: false,
    models: [],
    selected_model_id: null,
  })
  search.value = ''
  select(id)
  editingProfile.value = true
  void nextTick(() =>
    details.value?.querySelector<HTMLInputElement>('[data-profile-name] input')?.select(),
  )
}

async function removeProfile() {
  const profile = current.value
  if (!profile) return
  try {
    await confirmAction(format('modelProfileRemoveConfirm', profile.name), '', { danger: true })
  } catch {
    return
  }
  profiles.value = profiles.value.filter((item) => item.id !== profile.id)
  delete keyChanges.value[profile.id]
  if (activeId.value === profile.id) activeId.value = null
  select(activeId.value ?? profiles.value[0]?.id ?? '')
}

function activate(enabled: boolean) {
  if (!current.value) return
  current.value.enabled = enabled
  if (enabled) activeId.value ??= current.value.id
  else if (activeId.value === current.value.id)
    activeId.value = profiles.value.find((profile) => profile.enabled)?.id ?? null
}

function enableModel(profile: Profile, model: ProfileModel, enabled: boolean) {
  model.enabled = enabled
  if (enabled) profile.selected_model_id ??= model.model_id
  else if (profile.selected_model_id === model.model_id)
    profile.selected_model_id = profile.models.find((item) => item.enabled)?.model_id ?? null
}

function appendModels(profile: Profile, ids: string[]) {
  const defaults = saved.value?.model_defaults
  if (!defaults) return 0
  const models = profile.models
  const existing = new Set(models.map((model) => model.model_id))
  const newIds = ids.filter((id) => !existing.has(id)).slice(0, 1000 - models.length)
  models.push(...newIds.map((id) => ({ ...defaults, model_id: id, enabled: true })))
  profile.selected_model_id ??= models.find((model) => model.enabled)?.model_id ?? null
  return newIds.length
}

function startAddModel() {
  addingModel.value = true
  void nextTick(() => modelInput.value?.focus())
}

function cancelAddModel() {
  addingModel.value = false
  modelId.value = ''
}

function addModel() {
  const id = modelId.value.trim()
  if (!id || duplicateModel.value || !current.value) return
  if (appendModels(current.value, [id])) {
    editingModel.value = id
    modelId.value = ''
    addingModel.value = false
  }
}

async function removeModel(model: ProfileModel) {
  const profile = current.value
  if (!profile) return
  try {
    await confirmAction(format('modelRemoveConfirm', model.model_id), '', { danger: true })
  } catch {
    return
  }
  profile.models = profile.models.filter((item) => item.model_id !== model.model_id)
  if (profile.selected_model_id === model.model_id)
    profile.selected_model_id = profile.models.find((item) => item.enabled)?.model_id ?? null
  if (editingModel.value === model.model_id) editingModel.value = ''
}

async function loadCatalog(importModels: boolean) {
  const profile = current.value
  if (!profile || !canFetch.value || discovering.value || checking.value || saving.value) return
  const source = requestAddress.value
  const pending = importModels ? discovering : checking
  pending.value = profile.id
  try {
    await workbench.perform(async () => {
      const ids = unwrap(
        await api().GET('/api/v1/agent/profiles/{profile_id}/models', {
          params: {
            path: { profile_id: profile.id },
            query: isVertex.value ? { check_only: true } : undefined,
          },
        }),
      )
      if (!profiles.value.includes(profile) || address(profile) !== source) return
      if (!importModels) {
        ElMessage.success(t('modelConnectionVerified'))
        return
      }
      const count = appendModels(profile, ids)
      if (count) ElMessage.success(format('modelInventoryAdded', count))
      else ElMessage.info(t('modelInventoryUnchanged'))
    })
  } finally {
    pending.value = ''
  }
}

function revert() {
  if (saved.value) apply(saved.value)
  editingModel.value = ''
  addingModel.value = false
  modelId.value = ''
}

async function save() {
  if (!dirty.value || saving.value || discovering.value) return
  if (invalid.value) {
    showErrorToast(t('modelSettingsInvalid'))
    return
  }
  saving.value = true
  try {
    await workbench.perform(async () => {
      apply(
        await agent.saveProfiles({
          profiles: profiles.value.map((profile) => ({ ...profile, name: profile.name.trim() })),
          active_profile_id: activeId.value,
          api_keys: Object.fromEntries(
            Object.entries(keyChanges.value).map(([id, key]) => [id, key?.trim() ?? null]),
          ),
        }),
      )
    })
  } finally {
    saving.value = false
  }
}

function formKeys(event: KeyboardEvent) {
  if (!matchesShortcut(event, 'Ctrl+S')) return
  event.preventDefault()
  void save()
}

function profileKeys(event: KeyboardEvent) {
  const entries = Array.from((event.currentTarget as HTMLElement).querySelectorAll('button'))
  const index = entries.indexOf(event.target as HTMLButtonElement)
  if (index < 0) return
  const remove = matchesShortcut(event, 'Delete')
  if (event.key === 'ArrowUp' || event.key === 'ArrowDown') {
    event.preventDefault()
    entries[
      (index + (event.key === 'ArrowDown' ? 1 : entries.length - 1)) % entries.length
    ]?.focus()
  } else if (event.key === 'F2' || remove) {
    event.preventDefault()
    ;(event.target as HTMLButtonElement).click()
    if (remove) void removeProfile()
    else {
      editingProfile.value = true
      void nextTick(() =>
        details.value?.querySelector<HTMLInputElement>('[data-profile-name] input')?.select(),
      )
    }
  }
}
</script>

<template>
  <div v-if="!saved" class="model-empty" role="status">
    <Icon v-if="loadFailed" name="warning" :size="24" />
    <span v-else class="spinner" />
    <strong>{{ t(loadFailed ? 'modelSettingsLoadFailed' : 'modelSettingsLoading') }}</strong>
    <button v-if="loadFailed" type="button" class="button" @click="load">
      {{ t('modelSettingsRetry') }}
    </button>
  </div>
  <form
    v-else
    class="model-workspace"
    :aria-label="t('modelConfiguration')"
    @submit.prevent="save"
    @keydown="formKeys"
  >
    <fieldset class="model-grid" :disabled="saving">
      <aside class="profile-rail" :aria-label="t('modelProfiles')">
        <div class="profile-bar">
          <h3>{{ t('modelProfiles') }}</h3>
          <button
            type="button"
            class="agent-icon-button"
            :disabled="profiles.length >= 50"
            :aria-label="t('modelProfileNew')"
            :title="t('modelProfileNew')"
            @click="addProfile"
          >
            <Icon name="add" :size="17" />
          </button>
        </div>
        <el-input
          v-model="search"
          class="profile-search"
          :aria-label="t('modelProfileSearch')"
          :placeholder="t('modelProfileSearch')"
          clearable
        >
          <template #prefix><Icon name="search" :size="15" /></template>
        </el-input>
        <ul
          v-if="filteredProfiles.length"
          class="profile-list"
          data-own-keys
          @keydown="profileKeys"
        >
          <li v-for="profile in filteredProfiles" :key="profile.id">
            <button
              type="button"
              class="profile-item"
              :aria-current="profile.id === selectedId ? 'true' : undefined"
              @click="select(profile.id)"
            >
              <span
                class="provider-mark"
                :data-tone="palette[profiles.indexOf(profile) % palette.length]"
                >{{ (profile.name.trim() || '?').slice(0, 1).toUpperCase() }}</span
              >
              <span class="profile-text">
                <strong>{{ profile.name || t('modelProfileDefaultName') }}</strong>
                <small>{{ profile.models?.length ?? 0 }} {{ t('modelId') }}</small>
              </span>
              <span v-if="profile.enabled" class="status-pill ok">{{
                t('modelProfileActive')
              }}</span>
            </button>
          </li>
        </ul>
        <div v-else class="profile-no-matches">
          {{ t(profiles.length ? 'modelProfilesNoMatches' : 'modelProfilesEmpty') }}
        </div>
      </aside>

      <section
        v-if="current"
        :key="profile.id"
        ref="details"
        class="profile-details"
        :aria-label="profile.name"
      >
        <header class="provider-header">
          <div class="provider-title">
            <h3>{{ profile.name || t('modelProfileDefaultName') }}</h3>
            <button
              type="button"
              class="agent-icon-button"
              :aria-expanded="editingProfile"
              :aria-label="t('modelProfileName')"
              :title="t('modelProfileName')"
              @click="editingProfile = !editingProfile"
            >
              <Icon name="edit" :size="15" />
            </button>
          </div>
          <span class="provider-toggle"
            ><span>{{ t('modelProfileActivate') }}</span
            ><YSwitch
              :model-value="!!profile.enabled"
              :aria-label="t('modelProfileActivate')"
              @update:model-value="activate"
          /></span>
        </header>
        <div v-if="editingProfile" class="profile-edit">
          <el-input
            v-model="profile.name"
            data-profile-name
            :aria-label="t('modelProfileName')"
            maxlength="80"
            @keydown.enter.prevent="editingProfile = false"
          />
          <button
            type="button"
            class="agent-icon-button"
            :aria-label="t('modelProfileRemove')"
            :title="t('modelProfileRemove')"
            @click="removeProfile"
          >
            <Icon name="delete" :size="16" />
          </button>
        </div>

        <section class="profile-section">
          <div class="profile-section-head">
            <h4 id="profile-api-key">{{ t('modelApiKey') }}</h4>
            <span class="status-pill" :class="{ ok: savedKey && !keyPending }">{{
              t(
                keyPending
                  ? 'modelApiKeyPending'
                  : savedKey
                    ? 'modelApiKeySaved'
                    : 'modelApiKeyMissing',
              )
            }}</span>
          </div>
          <div class="profile-field">
            <el-input
              v-model="apiKey"
              type="password"
              autocomplete="new-password"
              maxlength="4096"
              :placeholder="savedKey ? '••••••••••••' : undefined"
              aria-labelledby="profile-api-key"
            />
            <button
              v-if="apiKey || savedKey"
              type="button"
              class="button"
              @click="keyChanges[profile.id] = null"
            >
              {{ t('modelApiKeyRemove') }}
            </button>
            <button
              type="button"
              class="button"
              :disabled="
                !canFetch ||
                !!discovering ||
                !!checking ||
                (isVertex && !savedProfile?.models?.length)
              "
              @click="loadCatalog(false)"
            >
              <span v-if="checking === profile.id" class="spinner small" />
              {{ t('modelConnectionCheck') }}
            </button>
          </div>
        </section>

        <section class="profile-section">
          <div class="profile-section-head">
            <h4 id="profile-api-address">{{ t('modelApiAddress') }}</h4>
            <YSelect
              v-model="profile.provider"
              :options="protocols"
              :aria-label="t('modelProfileProtocol')"
              variant="ghost"
            />
          </div>
          <div class="profile-field">
            <el-input
              v-model="profile.base_url"
              aria-labelledby="profile-api-address"
              :placeholder="addressPlaceholder"
              maxlength="2048"
            />
            <button
              type="button"
              class="button"
              :disabled="!profile.base_url"
              @click="profile.base_url = null"
            >
              {{ t('reset') }}
            </button>
          </div>
          <div v-if="requestAddress" class="profile-endpoint">
            <span>{{ t('modelRequestAddress') }}</span
            ><code>{{ requestAddress }}{{ requestPath }}</code>
          </div>
          <div v-if="changedOrigin && !keyPending" class="profile-endpoint" role="status">
            {{ t('modelApiKeyOriginChanged') }}
          </div>
        </section>

        <section class="profile-section">
          <div class="profile-section-head">
            <h4>
              {{ t('modelInventory') }}
              <span class="status-pill">{{ profile.models?.length ?? 0 }}</span>
            </h4>
            <div class="profile-actions">
              <button
                v-if="!isVertex"
                type="button"
                class="button"
                :disabled="!canFetch || !!discovering || !!checking"
                @click="loadCatalog(true)"
              >
                <span v-if="discovering === profile.id" class="spinner small" /><Icon
                  v-else
                  name="arrow_clockwise"
                  :size="15"
                />{{ t('modelInventoryFetch') }}
              </button>
              <button
                type="button"
                class="agent-icon-button model-add"
                :disabled="addingModel || (profile.models?.length ?? 0) >= 1000"
                :aria-label="t('addModel')"
                :title="t('addModel')"
                @click="startAddModel"
              >
                <Icon name="add" :size="17" />
              </button>
            </div>
          </div>
          <div v-if="addingModel" class="profile-field model-new">
            <el-input
              ref="modelInput"
              v-model="modelId"
              :aria-label="t('modelIdentifier')"
              :placeholder="t('modelIdentifierExample')"
              maxlength="200"
              @keydown.enter.prevent="addModel"
            />
            <button
              type="button"
              class="button"
              :disabled="!modelId.trim() || duplicateModel"
              @click="addModel"
            >
              {{ t('addModel') }}
            </button>
            <button
              type="button"
              class="agent-icon-button"
              :aria-label="t('cancel')"
              :title="t('cancel')"
              @click="cancelAddModel"
            >
              <Icon name="dismiss" :size="16" />
            </button>
          </div>
          <div v-if="addingModel && duplicateModel" class="profile-endpoint" role="status">
            {{ t('modelIdentifierDuplicate') }}
          </div>
          <div v-if="!profile.models?.length && !addingModel" class="model-empty model-empty-inset">
            <Icon name="sparkle" :size="25" /><strong>{{ t('modelInventoryEmpty') }}</strong>
          </div>
          <ul v-if="profile.models?.length" class="model-list">
            <li
              v-for="(model, index) in profile.models"
              :key="model.model_id"
              class="profile-model-card"
              :class="{ 'model-selected': profile.selected_model_id === model.model_id }"
            >
              <div class="model-row">
                <button
                  type="button"
                  class="model-choice"
                  :disabled="!model.enabled"
                  :aria-pressed="profile.selected_model_id === model.model_id"
                  :aria-label="format('modelSelect', model.model_id)"
                  @click="profile.selected_model_id = model.model_id"
                >
                  <span class="model-radio"><i /></span
                  ><span class="model-name">{{ model.model_id }}</span>
                </button>
                <span
                  v-if="model.supports_vision"
                  class="model-capability"
                  role="img"
                  :aria-label="t('supportsVision')"
                  ><Icon name="eye" :size="14"
                /></span>
                <span
                  v-if="model.reasoning_effort_supported"
                  class="model-capability"
                  role="img"
                  :aria-label="t('reasoningEffortSupported')"
                  ><Icon name="brain_circuit" :size="14"
                /></span>
                <button
                  type="button"
                  class="agent-icon-button"
                  :aria-expanded="editingModel === model.model_id"
                  :aria-label="format('modelEdit', model.model_id)"
                  :title="format('modelEdit', model.model_id)"
                  @click="editingModel = editingModel === model.model_id ? '' : model.model_id"
                >
                  <Icon name="settings" :size="16" />
                </button>
                <YSwitch
                  :model-value="model.enabled"
                  :aria-label="format('modelEnable', model.model_id)"
                  @update:model-value="enableModel(profile, model, $event)"
                />
                <button
                  type="button"
                  class="agent-icon-button"
                  :aria-label="format('modelRemove', model.model_id)"
                  :title="format('modelRemove', model.model_id)"
                  @click="removeModel(model)"
                >
                  <Icon name="subtract" :size="16" />
                </button>
              </div>
              <ModelOptions
                v-if="editingModel === model.model_id"
                v-model="profile.models[index]"
              />
            </li>
          </ul>
        </section>
      </section>
      <div v-else class="model-empty">
        <Icon name="plug_connected" :size="32" /><strong>{{ t('modelProfilesEmpty') }}</strong>
        <button class="button primary" type="button" @click="addProfile">
          {{ t('modelProfileNew') }}
        </button>
      </div>
    </fieldset>
    <footer class="model-footer">
      <span class="spacer" />
      <button class="button" type="button" :disabled="!dirty || saving" @click="revert">
        {{ t('cancel') }}
      </button>
      <button class="button primary" type="submit" :disabled="!dirty || saving || !!discovering">
        <span v-if="saving" class="spinner small" />{{ t('save') }}
      </button>
    </footer>
  </form>
</template>

<style scoped src="./model-settings.css"></style>
