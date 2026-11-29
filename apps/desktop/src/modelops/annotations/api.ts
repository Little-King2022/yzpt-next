import { api, unwrap } from '../../api/client'
import type { components } from '../../api/schema'

type Schemas = components['schemas']
export type AnnotationSpec = Schemas['AnnotationSpec']
export type AnnotationSample = Schemas['AnnotationSample']
export type AnnotationEdit = Schemas['AnnotationEdit']
export type GeometryEdit = Pick<AnnotationEdit, 'bbox' | 'polygon'>
export type Geometry = AnnotationSpec['geometry']

export const annotationApi = {
  async spec(task_id: string) {
    return unwrap(
      await api().GET('/api/v1/cv/tasks/{task_id}/annotation-spec', {
        params: { path: { task_id } },
      }),
    )
  },
  async putSpec(task_id: string, body: AnnotationSpec) {
    return unwrap(
      await api().PUT('/api/v1/cv/tasks/{task_id}/annotation-spec', {
        params: { path: { task_id } },
        body,
      }),
    )
  },
  async sample(dataset_id: string, limit: number, group_key: string, seed: number) {
    return unwrap(
      await api().GET('/api/v1/cv/datasets/{dataset_id}/annotation/sampling', {
        params: { path: { dataset_id }, query: { limit, group_key, seed } },
      }),
    )
  },
  async history(dataset_id: string) {
    return unwrap(
      await api().GET('/api/v1/cv/datasets/{dataset_id}/annotation/revisions', {
        params: { path: { dataset_id } },
      }),
    )
  },
  async diff(dataset_id: string, revision: number) {
    return unwrap(
      await api().GET('/api/v1/cv/datasets/{dataset_id}/annotation/revisions/{revision}/diff', {
        params: { path: { dataset_id, revision }, query: { limit: 0 } },
      }),
    )
  },
  async image(dataset_id: string, image_id: string, revision: number) {
    return unwrap(
      await api().GET('/api/v1/cv/datasets/{dataset_id}/annotation/images/{image_id}', {
        params: { path: { dataset_id, image_id }, query: { revision } },
      }),
    )
  },
  async queue(
    dataset_id: string,
    revision: number,
    offset = 0,
    code?: Schemas['AnnotationIssue']['code'],
  ) {
    return unwrap(
      await api().GET('/api/v1/cv/datasets/{dataset_id}/annotation/queue', {
        params: {
          path: { dataset_id },
          query: { revision, offset, include_pending: true, ...(code ? { code } : {}) },
        },
      }),
    )
  },
  async save(dataset_id: string, body: Schemas['AnnotationSave']) {
    return unwrap(
      await api().POST('/api/v1/cv/datasets/{dataset_id}/annotation/revisions', {
        params: { path: { dataset_id } },
        body,
      }),
    )
  },
  async accept(dataset_id: string, revision: number) {
    return unwrap(
      await api().PUT('/api/v1/cv/datasets/{dataset_id}/annotation/accepted-revision', {
        params: { path: { dataset_id } },
        body: { revision },
      }),
    )
  },
  async check(dataset_id: string, base_revision: number, candidate_id?: string) {
    return unwrap(
      await api().POST('/api/v1/cv/datasets/{dataset_id}/annotation/check', {
        params: { path: { dataset_id } },
        body: {
          base_revision,
          candidate_id,
          compare_candidate: true,
          duplicate_iou: 0.9,
          min_area: 9,
          model_iou: 0.35,
          model_confidence: 0.5,
        },
      }),
    )
  },
  async sam(dataset_id: string, body: Schemas['SamAnnotationRequest']) {
    return unwrap(
      await api().POST('/api/v1/cv/datasets/{dataset_id}/annotation/sam3', {
        params: { path: { dataset_id } },
        body,
      }),
    )
  },
}

export type AnnotationImage = Awaited<ReturnType<typeof annotationApi.image>>
export type AnnotationObject = AnnotationImage['objects'][number]
export type AnnotationDiff = Awaited<ReturnType<typeof annotationApi.diff>>
export type AnnotationQueue = Awaited<ReturnType<typeof annotationApi.queue>>
export type AnnotationIssue = AnnotationQueue['issues'][number]
