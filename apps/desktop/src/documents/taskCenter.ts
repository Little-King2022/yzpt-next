import type { Job } from '../stores/workbench'

export function filterTaskJobs(
  jobs: readonly Job[],
  query: string,
  state: string,
  observationNames: ReadonlyMap<string, string>,
): Job[] {
  const terms = query.trim().toLocaleLowerCase().split(/\s+/).filter(Boolean)
  return jobs.filter((job) => {
    if (state && job.state !== state) return false
    if (!terms.length) return true
    const observationId = String(
      job.params.target_observation_id || job.params.observation_id || '',
    )
    const searchable = [job.title, job.message, job.id, observationNames.get(observationId)]
      .filter(Boolean)
      .join(' ')
      .toLocaleLowerCase()
    return terms.every((term) => searchable.includes(term))
  })
}
