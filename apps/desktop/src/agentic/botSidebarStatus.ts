import type { components } from '../api/schema'
import { BOT_MAIN_SESSION_ID } from '../api/client'

type Run = Pick<components['schemas']['AgentRunView'], 'conversation_id' | 'status' | 'imported'>
type Delegation = Pick<components['schemas']['BotDelegationView'], 'status'>
type Channel = Pick<components['schemas']['ChannelHealthView'], 'enabled' | 'connected'>
const WORKING = new Set(['queued', 'running', 'waiting_job'])

/** A delegation summary includes waiting states, so only concrete records indicate work. */
export function botSidebarStatus(runs: Run[], delegations: Delegation[], channel?: Channel) {
  const statuses = [
    ...runs.filter(run => run.conversation_id === BOT_MAIN_SESSION_ID && !run.imported).map(run => run.status),
    ...delegations.map(item => item.status),
  ]
  return {
    working: statuses.some(status => WORKING.has(status)),
    attention: statuses.includes('waiting_approval') ? 'waiting_approval' as const
      : statuses.includes('waiting_input') ? 'waiting_input' as const : null,
    offline: !!channel?.enabled && !channel.connected,
  }
}
