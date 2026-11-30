import { defineStore } from 'pinia'
import { computed, onScopeDispose, ref, watch } from 'vue'
import { useAgent } from '../stores/agent'
import { useBot } from '../stores/bot'
import { useRuns } from '../stores/runs'
import { useWorkbench } from '../stores/workbench'
import { BOT_MAIN_SESSION_ID } from '../api/client'

export type PetMotion = 'idle' | 'thinking' | 'working' | 'completed'
interface Activity {
  id: string
  status: string
  title: string
  working: boolean
}
const isActive = (item: Activity) => ['queued', 'running', 'waiting_job'].includes(item.status)

export const useBotActivity = defineStore('bot-activity', () => {
  const agent = useAgent(), bot = useBot(), runs = useRuns(), workbench = useWorkbench()
  const celebration = ref<Activity>()
  let timer: ReturnType<typeof setTimeout> | undefined
  const activities = computed(() => {
    const items: Activity[] = []
    const delegated = new Set(bot.delegations.map(item => item.conversation_id))
    for (const task of bot.delegations) {
      items.push({
        id: 'delegation:' + task.id, status: task.status, title: task.title || task.goal,
        working: task.status === 'running' || task.status === 'waiting_job',
      })
    }
    for (const job of [...workbench.jobs, ...runs.homeJobs]) {
      // The owning run reports the final outcome of its jobs.
      if (job.owner_run_id && !['queued', 'running'].includes(job.state)) continue
      items.push({ id: 'job:' + job.id, status: job.state, title: job.title, working: job.state === 'running' })
    }
    for (const run of runs.runs) {
      if (run.parent_run_id || run.imported || delegated.has(run.conversation_id) ||
          (run.conversation_id !== BOT_MAIN_SESSION_ID && run.conversation_id !== agent.conversationId)) continue
      const working = run.status === 'waiting_job' || (run.status === 'running' && (
        runs.activeToolCalls.has(run.id) ||
        agent.transcripts.get(run.id)?.blocks.some(block => (block.kind === 'tool' || block.kind === 'subagent') && block.status === 'running')
      ))
      items.push({
        id: 'run:' + run.id, status: run.status, working: !!working,
        title: run.conversation_id === BOT_MAIN_SESSION_ID ? bot.botTitle : agent.title(run),
      })
    }
    return items
  })
  const live = computed(() => activities.value.filter(isActive))
  const current = computed(() => live.value.find(item => item.working) ?? live.value[0])
  function clearCelebration() {
    clearTimeout(timer)
    celebration.value = undefined
  }
  watch(activities, (next, previous) => {
    if (current.value) return clearCelebration()
    const activeIds = new Set(previous.filter(isActive).map(item => item.id))
    const finished = next.find(item => activeIds.has(item.id) && ['succeeded', 'completed'].includes(item.status))
    if (!finished) return
    clearCelebration()
    celebration.value = finished
    timer = setTimeout(clearCelebration, 1200)
  })
  watch(() => workbench.workspace.path, clearCelebration)
  onScopeDispose(clearCelebration)
  const motion = computed<PetMotion>(() => current.value?.working ? 'working'
    : current.value || agent.submitting ? 'thinking' : celebration.value ? 'completed' : 'idle')
  const title = computed(() => (current.value ?? celebration.value)?.title)
  return { motion, title }
})
