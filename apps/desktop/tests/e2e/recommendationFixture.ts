import type { ServerResponse } from 'node:http'

/** Keep background suggestion requests separate from the local model's conversational script. */
export function serveRecommendations(
  body: { model: string; stream?: boolean; messages: { role: string; content: string }[] },
  response: ServerResponse,
) {
  if (
    body.stream ||
    !body.messages.some((m) => m.role !== 'user' && String(m.content).includes('fact_ids'))
  )
    return false
  const prompt = body.messages.find((m) => m.role === 'user')?.content || ''
  const context = JSON.parse(prompt.split('\n')[0])
  const experiment = Object.entries(context.facts).find(([key]) => key.startsWith('experiments/'))
  const fact = context.facts.failure ? 'failure' : experiment?.[0] || Object.keys(context.facts)[0]
  const name = experiment ? (experiment[1] as { name: string }).name : '当前工作区'
  const items = ['查看', '检查', '梳理'].map((verb) => ({
    text: verb + name,
    fact_ids: [fact],
    capability: 'answer',
  }))
  response.writeHead(200, { 'content-type': 'application/json' }).end(
    JSON.stringify({
      id: 'suggestions',
      object: 'chat.completion',
      created: 1,
      model: body.model,
      choices: [
        {
          index: 0,
          finish_reason: 'stop',
          message: { role: 'assistant', content: JSON.stringify({ items }) },
        },
      ],
    }),
  )
  return true
}
